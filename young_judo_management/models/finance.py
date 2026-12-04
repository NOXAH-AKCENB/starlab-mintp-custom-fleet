from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from datetime import date
import re
from .member import MONTHS_FR

MONTH_SELECTION = [(str(m), label) for m, label in MONTHS_FR]

CHARGE_TYPES = [
    ('registration', 'Inscription'),
    ('monthly', 'Cotisation mensuelle'),
    ('subscription', 'Cotisation / abonnement'),
    ('license', 'Licence'),
    ('grading', 'Passage de grade'),
    ('competition', 'Compétition'),
    ('other', 'Autre')
]

PAYMENT_METHODS = [
    ('cash', 'Espèces'),
    ('orange_money', 'Orange Money'),
    ('mobile_money', 'Mobile Money'),
    ('bank', 'Virement'),
    ('card', 'Carte'),
    ('other', 'Autre')
]

def judo_next_number(env, code, company):
    """Prochain numéro de la séquence `code` propre à la société (créée au premier usage).

    La séquence générique (sans société) sert de modèle de préfixe. Une nouvelle séquence de société
    démarre après le plus grand numéro déjà utilisé par les enregistrements existants de cette société,
    pour ne pas recréer de doublons.
    """
    Seq = env['ir.sequence'].sudo()
    seq = Seq.search([('code', '=', code), ('company_id', '=', company.id)], limit=1)
    if not seq:
        base = Seq.search([('code', '=', code), ('company_id', '=', False)], limit=1)
        last = 0
        existing = env[code].sudo().with_context(active_test=False).search([('company_id', '=', company.id)])
        for name in existing.mapped('name'):
            match = re.search(r'(\d+)$', name or '')
            if match:
                last = max(last, int(match.group(1)))
        seq = Seq.create({
            'name': '%s - %s' % (base.name or code, company.name),
            'code': code,
            'company_id': company.id,
            'prefix': base.prefix or 'PAY/%(year)s/',
            'padding': base.padding or 5,
            'number_next': last + 1,
        })
    return seq.next_by_id()


class JudoCharge(models.Model):
    _name = 'judo.charge'
    _description = 'Somme due par un adhérent'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'due_date desc, id desc'

    name = fields.Char(string='Libellé', required=True, default=lambda self: _('Nouvel appel'))
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    member_id = fields.Many2one('judo.member', string='Adhérent', required=True, ondelete='cascade', tracking=True)
    family_id = fields.Many2one(related='member_id.family_id', string='Famille', store=True)
    charge_type = fields.Selection(CHARGE_TYPES, string='Type de frais', required=True, default='monthly', tracking=True)
    period_month = fields.Selection(MONTH_SELECTION, string='Mois concerné', default=lambda self: str(fields.Date.today().month))
    period_year = fields.Integer(string='Année', default=lambda self: fields.Date.today().year)
    due_date = fields.Date(string="Date d'échéance", default=fields.Date.context_today, required=True)
    period = fields.Char(string='Période / session')
    amount_due = fields.Monetary(string='Montant dû', required=True, currency_field='currency_id')
    amount_paid = fields.Monetary(string='Montant payé', compute='_compute_paid', store=True, currency_field='currency_id')
    balance = fields.Monetary(string='Solde restant', compute='_compute_paid', store=True, currency_field='currency_id')
    state = fields.Selection([('unpaid','Impayé'),('partial','Partiel'),('paid','Payé')], string='État', compute='_compute_paid', store=True)
    payment_ids = fields.One2many('judo.payment', 'charge_id', string='Paiements')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    notes = fields.Text(string='Notes')

    @api.onchange('member_id', 'charge_type', 'period_month', 'period_year')
    def _onchange_charge_details(self):
        month_dict = dict(MONTHS_FR)
        if self.charge_type == 'monthly':
            if self.member_id and self.member_id.monthly_fee and not self.amount_due:
                self.amount_due = self.member_id.monthly_fee
            if self.period_month and self.period_year:
                m_label = month_dict.get(int(self.period_month), '')
                self.period = f"{m_label} {self.period_year}"
                self.name = f"Cotisation {m_label} {self.period_year}"
                self.due_date = date(self.period_year, int(self.period_month), 10)
        elif self.charge_type:
            type_label = dict(CHARGE_TYPES).get(self.charge_type, '')
            if type_label and (not self.name or self.name == _('Nouvel appel')):
                self.name = type_label

    @api.depends('amount_due', 'payment_ids.amount', 'payment_ids.state')
    def _compute_paid(self):
        for rec in self:
            paid = sum(rec.payment_ids.filtered(lambda p: p.state == 'confirmed').mapped('amount'))
            rec.amount_paid = paid
            rec.balance = rec.amount_due - paid
            rec.state = 'paid' if rec.balance <= 0 else ('partial' if paid > 0 else 'unpaid')

    @api.constrains('member_id', 'company_id')
    def _check_member_company(self):
        for rec in self:
            if rec.member_id.company_id != rec.company_id:
                raise ValidationError(_('L’appel et l’adhérent doivent appartenir au même club.'))

    @api.constrains('amount_due')
    def _check_amount(self):
        for rec in self:
            if rec.amount_due < 0:
                raise ValidationError(_('Le montant dû ne peut pas être négatif.'))

class JudoPayment(models.Model):
    _name = 'judo.payment'
    _description = 'Paiement du club'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    name = fields.Char(string='N° Reçu', default='Nouveau', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    member_id = fields.Many2one('judo.member', string='Adhérent', required=True, ondelete='cascade', tracking=True)
    payment_reason = fields.Selection(CHARGE_TYPES, string='Type de paiement', required=True, default='monthly', tracking=True)
    period_month = fields.Selection(MONTH_SELECTION, string='Mois concerné', default=lambda self: str(fields.Date.today().month))
    period_year = fields.Integer(string='Année', default=lambda self: fields.Date.today().year)
    charge_id = fields.Many2one('judo.charge', string='Échéance / frais existant', domain="[('member_id', '=', member_id), ('balance', '>', 0)]")
    date = fields.Date(string='Date de paiement', default=fields.Date.context_today, required=True)
    amount = fields.Monetary(string='Montant payé', required=True, currency_field='currency_id')
    method = fields.Selection(PAYMENT_METHODS, string='Mode de paiement', default='cash', required=True)
    reference = fields.Char(string='Référence (ID Transaction)')
    family_payment_id = fields.Many2one('judo.family.payment', string='Paiement famille', readonly=True, copy=False, ondelete='set null')
    state = fields.Selection([('draft','Brouillon'),('confirmed','Confirmé'),('cancelled','Annulé')], string='État', default='draft', tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    notes = fields.Text(string='Notes')

    @api.onchange('member_id', 'payment_reason', 'period_month', 'period_year')
    def _onchange_member_or_reason(self):
        if self.member_id:
            self.company_id = self.member_id.company_id
            if not self.member_id.is_monthly_payer and self.payment_reason == 'monthly':
                self.payment_reason = 'license'
            if self.payment_reason == 'monthly':
                today = fields.Date.today()
                # Si la période choisie est antérieure à la date d'inscription de l'adhérent, ajuster au mois d'inscription ou au mois courant éligible
                if self.period_year and self.period_month and not self.member_id._is_month_eligible_for_member(self.period_year, int(self.period_month)):
                    if self.member_id.join_date:
                        if (self.member_id.join_date.year > today.year) or (self.member_id.join_date.year == today.year and self.member_id.join_date.month > today.month):
                            self.period_year = self.member_id.join_date.year
                            self.period_month = str(self.member_id.join_date.month)
                        else:
                            self.period_year = today.year
                            self.period_month = str(today.month)
                # Chercher si un appel existe déjà pour ce mois/année
                existing = self.env['judo.charge'].search([
                    ('member_id', '=', self.member_id.id),
                    ('charge_type', '=', 'monthly'),
                    ('period_month', '=', self.period_month),
                    ('period_year', '=', self.period_year),
                ], limit=1)
                if existing:
                    self.charge_id = existing.id
                    if existing.balance > 0:
                        self.amount = existing.balance
                else:
                    self.charge_id = False
                    self.amount = self.member_id.monthly_fee or 0.0
            else:
                # Chercher un appel impayé de ce type
                existing = self.env['judo.charge'].search([
                    ('member_id', '=', self.member_id.id),
                    ('charge_type', '=', self.payment_reason),
                    ('balance', '>', 0),
                ], limit=1)
                if existing:
                    self.charge_id = existing.id
                    self.amount = existing.balance
                else:
                    self.charge_id = False

    @api.onchange('charge_id')
    def _onchange_charge_id(self):
        if self.charge_id:
            self.payment_reason = self.charge_id.charge_type
            if self.charge_id.period_month:
                self.period_month = self.charge_id.period_month
            if self.charge_id.period_year:
                self.period_year = self.charge_id.period_year
            if self.charge_id.balance > 0:
                self.amount = self.charge_id.balance

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'Nouveau') == 'Nouveau':
                company = self.env['res.company'].browse(vals.get('company_id') or self.env.company.id)
                vals['name'] = judo_next_number(self.env, 'judo.payment', company)
        return super().create(vals_list)

    @api.constrains('amount')
    def _check_amount(self):
        for rec in self:
            if rec.amount <= 0:
                raise ValidationError(_('Le montant du paiement doit être supérieur à zéro.'))

    def _ensure_charge_linked(self):
        """Crée ou rattache automatiquement l'appel de cotisation / frais correspondant."""
        self.ensure_one()
        if self.charge_id:
            return self.charge_id

        month_dict = dict(MONTHS_FR)
        type_dict = dict(CHARGE_TYPES)

        if self.payment_reason == 'monthly':
            if not self.period_month or not self.period_year:
                raise UserError(_('Veuillez sélectionner le mois et l’année de la cotisation mensuelle.'))
            existing = self.env['judo.charge'].search([
                ('member_id', '=', self.member_id.id),
                ('charge_type', '=', 'monthly'),
                ('period_month', '=', self.period_month),
                ('period_year', '=', self.period_year),
            ], limit=1)
            if existing:
                self.charge_id = existing.id
                return existing

            m_label = month_dict.get(int(self.period_month), '')
            amount_due = self.member_id.monthly_fee if self.member_id.monthly_fee > 0 else self.amount
            charge = self.env['judo.charge'].create({
                'name': f"Cotisation {m_label} {self.period_year}",
                'member_id': self.member_id.id,
                'company_id': self.company_id.id,
                'charge_type': 'monthly',
                'period_month': self.period_month,
                'period_year': self.period_year,
                'period': f"{m_label} {self.period_year}",
                'due_date': date(self.period_year, int(self.period_month), 10),
                'amount_due': amount_due,
            })
            self.charge_id = charge.id
            return charge
        else:
            label = type_dict.get(self.payment_reason, _('Frais'))
            charge = self.env['judo.charge'].create({
                'name': f"{label} - {self.member_id.name}",
                'member_id': self.member_id.id,
                'company_id': self.company_id.id,
                'charge_type': self.payment_reason,
                'due_date': self.date,
                'amount_due': self.amount,
            })
            self.charge_id = charge.id
            return charge

    def action_confirm(self):
        for rec in self:
            if rec.state != 'draft':
                continue
            if rec.member_id.company_id != rec.company_id:
                raise UserError(_('Le paiement et l’adhérent doivent appartenir au même club.'))
            if rec.payment_reason == 'monthly' and rec.period_month and rec.period_year:
                if not rec.member_id._is_month_eligible_for_member(rec.period_year, int(rec.period_month)):
                    raise UserError(_("Ce mois est antérieur à la date d'inscription de l'adhérent (%s).") % rec.member_id.join_date)
            rec._ensure_charge_linked()
            if rec.charge_id and rec.amount > rec.charge_id.balance:
                raise UserError(_('Le paiement dépasse le solde restant de cet appel (%s).') % rec.charge_id.balance)
            if rec.charge_id and rec.charge_id.company_id != rec.company_id:
                raise UserError(_('Le paiement et l’appel doivent appartenir au même club.'))
            rec.state = 'confirmed'
            if rec.charge_id:
                rec.charge_id._compute_paid()
            if rec.payment_reason == 'license':
                holders = self.env['judo.license.holder'].search([
                    ('member_id', '=', rec.member_id.id),
                    ('session_year', '=', rec.period_year or rec.date.year),
                ])
                for h in holders:
                    if rec.charge_id and h.charge_id and h.charge_id.id != rec.charge_id.id:
                        continue
                    if not h.charge_id and rec.charge_id:
                        h.charge_id = rec.charge_id.id
                    if h.payment_ok:
                        h.state = 'active'
                        if not h.license_number:
                            h.license_number = f"LIC-{h.session_year}-{rec.member_id.id:04d}-{h.id}"
                        h.member_id._compute_license_status()
                if rec.charge_id.balance > 0:
                    rec.message_post(body=_(
                        'Paiement partiel confirmé (%s). Déjà payé : %s — Reste à payer pour solder : %s.'
                    ) % (rec.amount, rec.charge_id.amount_paid, rec.charge_id.balance))
                else:
                    rec.message_post(body=_('Paiement confirmé. L’appel / mois est entièrement soldé.'))
            else:
                rec.message_post(body=_('Paiement confirmé. Le reçu de caisse peut être imprimé.'))

    def action_cancel(self):
        self.write({'state': 'cancelled'})

    def action_print_receipt(self):
        self.ensure_one()
        if self.state != 'confirmed':
            raise UserError(_('Seuls les paiements confirmés peuvent faire l’objet d’un reçu.'))
        return self.env.ref('young_judo_management.action_report_payment_receipt').report_action(self)

class JudoReminderWizard(models.TransientModel):
    _name = 'judo.reminder.wizard'
    _description = 'Génération des relances PDF'

    member_id = fields.Many2one('judo.member', string='Adhérent')
    family_id = fields.Many2one('judo.family', string='Famille')

    def action_print(self):
        self.ensure_one()
        if self.member_id:
            return self.env.ref('young_judo_management.action_report_member_reminder').report_action(self.member_id)
        if self.family_id:
            return self.env.ref('young_judo_management.action_report_family_reminder').report_action(self.family_id)
        raise UserError(_('Sélectionnez un adhérent ou une famille.'))


class JudoFinancialOperation(models.Model):
    _name = 'judo.financial.operation'
    _description = 'Dépenses et salaires du club'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date desc, id desc'

    name = fields.Char(string='Libellé', required=True, tracking=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    date = fields.Date(string='Date', required=True, default=fields.Date.context_today, tracking=True)
    operation_type = fields.Selection([('expense', 'Dépense'), ('salary', 'Salaire payé')], string='Nature', required=True, default='expense', tracking=True)
    category = fields.Selection([('rent', 'Loyer'), ('transport', 'Transport'), ('equipment', 'Matériel'), ('utilities', 'Eau / Électricité'), ('salary', 'Salaire'), ('maintenance', 'Entretien'), ('other', 'Autre')], string='Catégorie', required=True, default='other')
    employee_id = fields.Many2one('hr.employee', string='Employé concerné')
    amount = fields.Monetary(string='Montant', required=True, currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', required=True, default=lambda self: self.env.company.currency_id)
    payment_method = fields.Selection([('cash', 'Espèces'), ('orange_money', 'Orange Money'), ('mobile_money', 'Mobile Money'), ('bank', 'Virement'), ('other', 'Autre')], string='Mode de paiement', default='cash', required=True)
    reference = fields.Char(string='Référence')
    state = fields.Selection([('draft', 'Brouillon'), ('paid', 'Payée'), ('cancelled', 'Annulée')], string='État', default='draft', tracking=True)
    notes = fields.Text(string='Observations')

    def action_mark_paid(self):
        for rec in self:
            if rec.amount <= 0:
                raise UserError(_('Le montant doit être supérieur à zéro.'))
            rec.state = 'paid'

    def action_cancel(self):
        self.write({'state': 'cancelled'})


class JudoFinancialReportWizard(models.TransientModel):
    _name = 'judo.financial.report.wizard'
    _description = 'État financier périodique du club'

    period_type = fields.Selection([('month', 'Mensuel'), ('year', 'Annuel')], string='Période', required=True, default='month')
    year = fields.Integer(string='Année', required=True, default=lambda self: fields.Date.today().year)
    month = fields.Selection([(str(i), str(i).zfill(2)) for i in range(1, 13)], string='Mois', default=lambda self: str(fields.Date.today().month))
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)

    def action_print_report(self):
        self.ensure_one()
        return self.env.ref('young_judo_management.action_report_financial_summary').report_action(self)
