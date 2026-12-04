from datetime import date

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .finance import CHARGE_TYPES, MONTH_SELECTION, PAYMENT_METHODS, judo_next_number


class JudoMonth(models.Model):
    """Les 12 mois, pour choisir plusieurs mois (non forcément consécutifs) sur un paiement."""
    _name = 'judo.month'
    _description = 'Mois'
    _order = 'number'

    name = fields.Char(required=True, translate=True)
    number = fields.Integer(required=True)

    _sql_constraints = [('unique_number', 'unique(number)', 'Ce mois existe déjà.')]


class JudoFamilyPayment(models.Model):
    _name = 'judo.family.payment'
    _description = 'Paiement groupé d’une famille'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    name = fields.Char(string='N° Reçu famille', default='Nouveau', readonly=True, copy=False)
    family_id = fields.Many2one('judo.family', string='Famille', required=True, tracking=True)
    company_id = fields.Many2one(related='family_id.company_id', store=True, readonly=True)
    date = fields.Date(string='Date de paiement', default=fields.Date.context_today, required=True)
    amount = fields.Monetary(string='Montant reçu', required=True, currency_field='currency_id')
    method = fields.Selection(PAYMENT_METHODS, string='Mode de paiement', default='cash', required=True)
    reference = fields.Char(string='Référence (ID Transaction)')
    distribution_mode = fields.Selection(
        [('auto', 'Automatique (impayé le plus ancien d’abord)'), ('manual', 'Manuelle (ligne par ligne)')],
        string='Répartition', default='auto', required=True,
        help="Automatique : si aucune ligne n'est saisie, la répartition est faite à la confirmation. "
             "Dans les deux modes, le bouton « Répartir automatiquement » pré-remplit les lignes, que vous pouvez ensuite corriger.")
    payment_reason = fields.Selection(
        [('all', 'Tous les motifs (impayé le plus ancien d’abord)')] + CHARGE_TYPES,
        string='Motif du paiement', default='all', required=True, tracking=True,
        help="Limite la répartition aux appels de ce type (cotisation, licence, passage de grade…). "
             "Les appels doivent exister : pour les licences et les grades, générez-les d'abord dans leur session.")
    # OBSOLÈTE (remplacé par period_month_ids) : conservé pour ne pas perdre les données existantes.
    period_month = fields.Selection(MONTH_SELECTION, string='Mois concerné (ancien)')
    period_month_ids = fields.Many2many(
        'judo.month', 'judo_family_payment_month_rel', 'payment_id', 'month_id', string='Mois concernés',
        help="Optionnel : un ou plusieurs mois, pas forcément consécutifs. Les cotisations de ces mois sont "
             "créées si elles manquent, puis le montant est réparti sur elles. Vide = impayés les plus anciens.")
    period_year = fields.Integer(string='Année', help="Optionnel : limite la répartition à cette année de cotisation.")
    candidate_charge_ids = fields.Many2many('judo.charge', compute='_compute_candidate_charges', string='Appels concernés')
    line_ids = fields.One2many('judo.family.payment.line', 'family_payment_id', string='Répartition par enfant')
    payment_ids = fields.One2many('judo.payment', 'family_payment_id', string='Paiements générés', readonly=True)
    state = fields.Selection([('draft', 'Brouillon'), ('confirmed', 'Confirmé'), ('cancelled', 'Annulé')],
                             default='draft', tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    notes = fields.Text(string='Notes')
    allocated_amount = fields.Monetary(string='Réparti', compute='_compute_allocation', currency_field='currency_id')
    remaining_to_allocate = fields.Monetary(string='Reste à répartir', compute='_compute_allocation', currency_field='currency_id')
    family_balance = fields.Monetary(string='Reste dû par la famille', compute='_compute_family_balance', currency_field='currency_id')

    @api.depends('amount', 'line_ids.amount')
    def _compute_allocation(self):
        for rec in self:
            allocated = sum(rec.line_ids.mapped('amount'))
            rec.allocated_amount = allocated
            rec.remaining_to_allocate = rec.amount - allocated

    def _compute_family_balance(self):
        for rec in self:
            charges = rec.family_id.member_ids.filtered('active').mapped('charge_ids')
            rec.family_balance = sum(c.balance for c in charges if c.balance > 0)

    @api.onchange('family_id')
    def _onchange_family_id(self):
        self.line_ids = [(5, 0, 0)]
        if self.family_id:
            self.amount = self.family_id.total_reminder_due

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'Nouveau') == 'Nouveau':
                family = self.env['judo.family'].browse(vals.get('family_id'))
                company = family.company_id or self.env.company
                vals['name'] = judo_next_number(self.env, 'judo.family.payment', company)
        return super().create(vals_list)

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError(_('Le montant du paiement doit être supérieur à zéro.'))

    def _open_charges(self, materialize=False):
        """Appels impayés de la famille correspondant au motif choisi, du plus ancien au plus récent.

        materialize=True crée d'abord les cotisations mensuelles manquantes (à utiliser seulement dans une action,
        jamais dans un calcul).
        """
        self.ensure_one()
        members = self.family_id.member_ids.filtered('active')
        months = self._selected_months()
        year = self._selected_year()
        if materialize and self.payment_reason in ('all', 'monthly'):
            if months:
                for member in members:
                    for m in months:
                        member._ensure_month_charge(year, m)
            else:
                members._ensure_pending_month_charges()
        charges = members.mapped('charge_ids').filtered(lambda c: c.balance > 0)
        if self.payment_reason != 'all':
            charges = charges.filtered(lambda c: c.charge_type == self.payment_reason)
            if self.payment_reason == 'monthly':
                if months:
                    charges = charges.filtered(
                        lambda c: c.period_year == year and c.period_month and int(c.period_month) in months)
                elif self.period_year:
                    charges = charges.filtered(lambda c: c.period_year == self.period_year)
        if not months:
            # Sans mois choisis : un mois ni consommé (aucune présence) ni entamé n'est pas dû.
            consumed = {}

            def _is_due(c):
                if c.charge_type != 'monthly' or c.amount_paid > 0 or not (c.period_year and c.period_month):
                    return True
                if c.member_id.id not in consumed:
                    consumed[c.member_id.id] = c.member_id._consumed_months()
                return (c.period_year, int(c.period_month)) in consumed[c.member_id.id]
            charges = charges.filtered(_is_due)
        return charges.sorted(key=lambda c: (c.due_date or fields.Date.today(), c.member_id.id, c.id))

    def _selected_months(self):
        """Numéros des mois choisis (seulement pour un paiement de cotisation mensuelle)."""
        if self.payment_reason != 'monthly':
            return []
        return sorted(self.period_month_ids.mapped('number'))

    def _selected_year(self):
        return self.period_year or (self.date or fields.Date.today()).year

    def _planned_monthly_total(self):
        """Montant attendu pour les mois choisis : soldes des appels existants + cotisation des mois sans appel."""
        self.ensure_one()
        months, year = self._selected_months(), self._selected_year()
        total = 0.0
        for member in self.family_id.member_ids.filtered('active'):
            if not member.is_monthly_payer or member.monthly_fee <= 0:
                continue
            for m in months:
                if not member._is_month_eligible_for_member(year, m):
                    continue
                existing = member.charge_ids.filtered(
                    lambda c: c.charge_type == 'monthly' and c.period_year == year and c.period_month == str(m))
                total += sum(existing.mapped('balance')) if existing else member.monthly_fee
        return total

    @api.depends('family_id', 'payment_reason', 'period_month_ids', 'period_year', 'date')
    def _compute_candidate_charges(self):
        for rec in self:
            rec.candidate_charge_ids = rec._open_charges() if rec.family_id else False

    @api.onchange('payment_reason', 'period_month_ids', 'period_year')
    def _onchange_reason(self):
        self.line_ids = [(5, 0, 0)]
        if self.family_id:
            if self._selected_months():
                self.amount = self._planned_monthly_total()
            elif self.payment_reason != 'all':
                self.amount = sum(self._open_charges().mapped('balance'))
            else:
                self.amount = self.family_id.total_reminder_due

    def action_distribute(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Seul un paiement en brouillon peut être réparti.'))
            rec.line_ids.unlink()
            remaining = rec.amount
            vals = []
            for charge in rec._open_charges(materialize=True):
                if rec.currency_id.is_zero(remaining) or remaining < 0:
                    break
                take = min(charge.balance, remaining)
                vals.append({'family_payment_id': rec.id, 'charge_id': charge.id,
                             'member_id': charge.member_id.id, 'amount': take})
                remaining -= take
            if rec.payment_reason == 'license' and remaining > 0 and not rec.currency_id.is_zero(remaining):
                # Enfants sans appel de licence cette année : l'appel sera créé à la confirmation.
                year = rec.date.year
                session = self.env['judo.license.session'].search(
                    [('company_id', '=', rec.company_id.id), ('session_year', '=', year)], limit=1)
                if session and session.fee_amount > 0:
                    members = rec.family_id.member_ids.filtered('active')
                    with_charge = members.filtered(lambda m: any(
                        c.charge_type == 'license' and c.period_year == year for c in m.charge_ids))
                    for member in members - with_charge:
                        if rec.currency_id.is_zero(remaining) or remaining < 0:
                            break
                        take = min(session.fee_amount, remaining)
                        vals.append({'family_payment_id': rec.id, 'member_id': member.id, 'amount': take})
                        remaining -= take
            self.env['judo.family.payment.line'].create(vals)
        return True

    def _license_charge(self, member, year):
        """Appel de licence de l'adhérent pour l'année (session et inscription créées si besoin)."""
        self.ensure_one()
        Session = self.env['judo.license.session']
        session = Session.search([('company_id', '=', member.company_id.id), ('session_year', '=', year)], limit=1)
        if not session:
            session = Session.create({
                'name': _('Olympiade / Licences %s') % year,
                'company_id': member.company_id.id,
                'session_year': year,
                'fee_amount': 0.0,
            })
        holder = session.holder_ids.filtered(lambda h: h.member_id == member)[:1]
        if not holder:
            holder = self.env['judo.license.holder'].create({'session_id': session.id, 'member_id': member.id})
        if not holder.charge_id and session.fee_amount > 0:
            holder.charge_id = self.env['judo.charge'].create({
                'name': _('Licence sportive %s - %s') % (year, session.name),
                'member_id': member.id,
                'company_id': session.company_id.id,
                'charge_type': 'license',
                'period_year': year,
                'due_date': session.date_from or date(year, 1, 10),
                'period': f"Année {year} (01/01/{year} - 31/12/{year})",
                'amount_due': session.fee_amount,
            })
        return holder.charge_id

    def action_confirm(self):
        for rec in self:
            if rec.state != 'draft':
                continue
            if not rec.line_ids and rec.distribution_mode == 'auto':
                rec.action_distribute()
            if not rec.line_ids:
                raise UserError(_('Aucune ligne de répartition : utilisez « Répartir automatiquement » ou saisissez les lignes.'))
            if not rec.currency_id.is_zero(rec.amount - sum(rec.line_ids.mapped('amount'))):
                raise UserError(_(
                    'Le total réparti (%s) doit être égal au montant reçu (%s). '
                    'Si la famille paie plus que son solde, réduisez le montant ou ajoutez un appel.'
                ) % (sum(rec.line_ids.mapped('amount')), rec.amount))
            per_charge = {}
            for line in rec.line_ids:
                if line.amount <= 0:
                    raise UserError(_('Chaque ligne doit avoir un montant supérieur à zéro.'))
                if line.member_id.family_id != rec.family_id:
                    raise UserError(_("%s n'appartient pas à cette famille.") % line.member_id.name)
                if line.charge_id:
                    if line.charge_id.member_id != line.member_id:
                        raise UserError(_("L'appel « %s » n'est pas celui de %s.") % (line.charge_id.display_name, line.member_id.name))
                    per_charge[line.charge_id] = per_charge.get(line.charge_id, 0.0) + line.amount
                else:
                    if rec.payment_reason == 'all':
                        raise UserError(_(
                            "Pour %s aucun appel n'est sélectionné : choisissez un motif de paiement "
                            "(le nouvel appel sera créé automatiquement)."
                        ) % line.member_id.name)
                    if rec.payment_reason == 'monthly' and len(rec._selected_months()) != 1:
                        raise UserError(_(
                            "Pour %s aucun appel n'est sélectionné : choisissez l'appel du mois concerné "
                            "(ou un seul mois dans « Mois concernés » pour le créer automatiquement)."
                        ) % line.member_id.name)
            for charge, total in per_charge.items():
                if total > charge.balance + 0.005:
                    raise UserError(_("Le montant réparti sur « %s » (%s) dépasse son solde (%s).") % (
                        charge.display_name, total, charge.balance))
            Payment = self.env['judo.payment']
            for line in rec.line_ids:
                member = line.member_id
                charge = line.charge_id
                reason = charge.charge_type if charge else rec.payment_reason
                vals = {
                    'company_id': rec.company_id.id,
                    'member_id': member.id,
                    'payment_reason': reason,
                    'date': rec.date,
                    'amount': line.amount,
                    'method': rec.method,
                    'reference': rec.reference,
                    'notes': _('Paiement famille %s') % rec.name,
                    'family_payment_id': rec.id,
                }
                if charge:
                    vals.update({
                        'charge_id': charge.id,
                        'period_month': charge.period_month if reason == 'monthly' else False,
                        'period_year': charge.period_year or rec.date.year,
                    })
                elif reason == 'monthly':
                    vals.update({'period_month': str(rec._selected_months()[0]), 'period_year': rec._selected_year()})
                else:
                    vals.update({'period_month': False, 'period_year': rec.date.year})
                    if reason == 'license':
                        new_charge = rec._license_charge(member, rec.date.year)
                        if new_charge:
                            vals['charge_id'] = new_charge.id
                # Sans appel, le paiement crée lui-même l'appel manquant (même logique que le paiement individuel).
                payment = Payment.create(vals)
                payment.action_confirm()
            rec.state = 'confirmed'
            rec.message_post(body=_('Paiement famille confirmé : %s réparti sur %s ligne(s).') % (rec.amount, len(rec.line_ids)))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state == 'confirmed':
                raise UserError(_('Ce paiement est confirmé : annulez les paiements individuels générés.'))
            rec.state = 'cancelled'
        return True


class JudoFamilyPaymentLine(models.Model):
    _name = 'judo.family.payment.line'
    _description = 'Ligne de répartition d’un paiement famille'
    _order = 'id'

    family_payment_id = fields.Many2one('judo.family.payment', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='family_payment_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one(related='family_payment_id.currency_id', readonly=True)
    member_id = fields.Many2one('judo.member', string='Enfant', required=True)
    charge_id = fields.Many2one(
        'judo.charge', string='Appel / frais',
        help="Laisser vide pour créer automatiquement l'appel manquant (selon le motif du paiement).")
    charge_balance = fields.Monetary(related='charge_id.balance', string='Solde de l’appel', currency_field='currency_id')
    amount = fields.Monetary(string='Montant affecté', required=True, currency_field='currency_id')

    @api.onchange('charge_id')
    def _onchange_charge_id(self):
        if self.charge_id:
            self.member_id = self.charge_id.member_id
            self.amount = self.charge_id.balance
