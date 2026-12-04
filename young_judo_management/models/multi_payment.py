from odoo import api, fields, models, _
from odoo.exceptions import UserError

from .finance import PAYMENT_METHODS


class JudoMemberMultiPayment(models.TransientModel):
    """Paiement de plusieurs mois de cotisation d'un adhérent en une seule opération.

    Génère un paiement (et un reçu) par mois, rattaché à l'appel de cotisation du mois :
    les soldes, la grille de la fiche adhérent et les relances restent donc exacts mois par mois.
    """
    _name = 'judo.member.multi.payment'
    _description = "Paiement de plusieurs mois d'un adhérent"

    member_id = fields.Many2one('judo.member', string='Adhérent', required=True)
    company_id = fields.Many2one(related='member_id.company_id', readonly=True)
    currency_id = fields.Many2one('res.currency', related='member_id.currency_id', readonly=True)
    monthly_fee = fields.Monetary(related='member_id.monthly_fee', string='Cotisation mensuelle', currency_field='currency_id')
    period_year = fields.Integer(string='Année', required=True, default=lambda self: fields.Date.today().year)
    period_month_ids = fields.Many2many(
        'judo.month', 'judo_multi_payment_month_rel', 'wizard_id', 'month_id', string='Mois concernés',
        help="Un ou plusieurs mois, pas forcément consécutifs.")
    date = fields.Date(string='Date de paiement', default=fields.Date.context_today, required=True)
    method = fields.Selection(PAYMENT_METHODS, string='Mode de paiement', default='cash', required=True)
    reference = fields.Char(string='Référence (ID Transaction)')
    planned_amount = fields.Monetary(string='Total des mois choisis', compute='_compute_planned_amount', currency_field='currency_id')
    amount = fields.Monetary(string='Montant reçu', required=True, currency_field='currency_id')

    def _month_numbers(self):
        return sorted(self.period_month_ids.mapped('number'))

    def _month_balance(self, month):
        """Reste à payer pour un mois : solde de l'appel existant, sinon cotisation mensuelle."""
        self.ensure_one()
        member, year = self.member_id, self.period_year
        existing = member.charge_ids.filtered(
            lambda c: c.charge_type == 'monthly' and c.period_year == year and c.period_month == str(month))
        return sum(existing.mapped('balance')) if existing else member.monthly_fee

    @api.depends('member_id', 'period_year', 'period_month_ids')
    def _compute_planned_amount(self):
        for rec in self:
            total = 0.0
            if rec.member_id and rec.member_id.is_monthly_payer:
                for m in rec._month_numbers():
                    if rec.member_id._is_month_eligible_for_member(rec.period_year, m):
                        total += rec._month_balance(m)
            rec.planned_amount = total

    @api.onchange('member_id', 'period_year', 'period_month_ids')
    def _onchange_months(self):
        self.amount = self.planned_amount

    def action_confirm(self):
        self.ensure_one()
        member, year = self.member_id, self.period_year
        months = self._month_numbers()
        if not months:
            raise UserError(_('Choisissez au moins un mois.'))
        if not member.is_monthly_payer or member.monthly_fee <= 0:
            raise UserError(_("%s n'a pas de cotisation mensuelle définie.") % member.name)
        if self.amount <= 0:
            raise UserError(_('Le montant reçu doit être supérieur à zéro.'))
        month_names = {m.number: m.name for m in self.env['judo.month'].search([])}
        # Validation complète avant toute écriture.
        charges = []
        for m in months:
            if not member._is_month_eligible_for_member(year, m):
                raise UserError(_("%(month)s %(year)s est antérieur à l'inscription de %(name)s.") % {
                    'month': month_names.get(m, m), 'year': year, 'name': member.name})
            charge = member._ensure_month_charge(year, m)
            if charge and charge.balance > 0:
                charges.append((m, charge))
        if not charges:
            raise UserError(_('Les mois choisis sont déjà entièrement payés.'))
        total_balance = sum(c.balance for _m, c in charges)
        if self.amount > total_balance + 0.005:
            raise UserError(_('Le montant reçu (%(amount)s) dépasse le total dû pour les mois choisis (%(total)s).') % {
                'amount': self.amount, 'total': total_balance})
        remaining = self.amount
        payments = self.env['judo.payment']
        for m, charge in charges:
            if self.currency_id.is_zero(remaining) or remaining < 0:
                break
            take = min(charge.balance, remaining)
            payment = self.env['judo.payment'].create({
                'company_id': member.company_id.id,
                'member_id': member.id,
                'payment_reason': 'monthly',
                'charge_id': charge.id,
                'period_month': str(m),
                'period_year': year,
                'date': self.date,
                'amount': take,
                'method': self.method,
                'reference': self.reference,
                'notes': _('Paiement groupé de %s mois') % len(months),
            })
            payment.action_confirm()
            payments |= payment
            remaining -= take
        # Un mois payé n'est plus « non consommé » : on retire le marquage manuel éventuel.
        paid_months = {m for m, c in charges if c.amount_paid > 0}
        member.skipped_month_ids.filtered(lambda s: s.year == year and int(s.month) in paid_months).unlink()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Paiements générés'),
            'res_model': 'judo.payment',
            'view_mode': 'tree,form',
            'domain': [('id', 'in', payments.ids)],
        }
