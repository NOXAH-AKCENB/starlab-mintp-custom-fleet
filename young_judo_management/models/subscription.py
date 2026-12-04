from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

PLAN_TYPES = [
    ('period', 'Périodique (jusqu’à une date)'),
    ('sessions', 'À séances (jusqu’à épuisement)'),
]


class JudoSubscriptionPlan(models.Model):
    _name = 'judo.subscription.plan'
    _description = 'Formule de cotisation'
    _order = 'sequence, name'

    name = fields.Char(string='Formule', required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    plan_type = fields.Selection(PLAN_TYPES, string='Type', required=True, default='period')
    price = fields.Monetary(string='Prix', required=True, currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    duration_months = fields.Integer(
        string='Durée (mois)', default=1,
        help="Cotisation périodique : elle s'achève à la date de fin, quel que soit le nombre de séances suivies.")
    sessions_count = fields.Integer(
        string='Nombre de séances', default=10,
        help="Cotisation à séances : elle dure tant que toutes les séances n'ont pas été consommées.")
    category_id = fields.Many2one('judo.category', string='Catégorie concernée')
    unit_price = fields.Monetary(string='Prix par séance', compute='_compute_unit_price', currency_field='currency_id')

    @api.depends('plan_type', 'price', 'sessions_count')
    def _compute_unit_price(self):
        for rec in self:
            rec.unit_price = rec.price / rec.sessions_count if rec.plan_type == 'sessions' and rec.sessions_count else 0.0

    @api.constrains('plan_type', 'duration_months', 'sessions_count', 'price')
    def _check_plan(self):
        for rec in self:
            if rec.price < 0:
                raise ValidationError(_('Le prix ne peut pas être négatif.'))
            if rec.plan_type == 'period' and rec.duration_months <= 0:
                raise ValidationError(_('Indiquez une durée (en mois) supérieure à zéro.'))
            if rec.plan_type == 'sessions' and rec.sessions_count <= 0:
                raise ValidationError(_('Indiquez un nombre de séances supérieur à zéro.'))


class JudoSubscription(models.Model):
    _name = 'judo.subscription'
    _description = 'Cotisation (abonnement) d’un adhérent'
    _inherit = ['mail.thread']
    _order = 'start_date desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    member_id = fields.Many2one('judo.member', string='Adhérent', required=True, ondelete='cascade', tracking=True)
    company_id = fields.Many2one(related='member_id.company_id', store=True, readonly=True)
    plan_id = fields.Many2one('judo.subscription.plan', string='Formule', required=True, tracking=True,
                              domain="[('company_id', '=', company_id)]")
    plan_type = fields.Selection(related='plan_id.plan_type', store=True, readonly=True)
    start_date = fields.Date(string='Début', required=True, default=fields.Date.context_today, tracking=True)
    end_date = fields.Date(string='Fin', compute='_compute_end_date', store=True, readonly=False, tracking=True,
                           help="Cotisation périodique : date d'échéance (calculée d'après la durée, modifiable).")
    price = fields.Monetary(string='Prix', compute='_compute_price', store=True, readonly=False, currency_field='currency_id')
    sessions_total = fields.Integer(string='Séances incluses', compute='_compute_sessions_total', store=True, readonly=False)
    attendance_ids = fields.One2many('judo.attendance', 'subscription_id', string='Présences décomptées')
    sessions_used = fields.Integer(string='Séances consommées', compute='_compute_sessions')
    sessions_left = fields.Integer(string='Séances restantes', compute='_compute_sessions')
    state = fields.Selection(
        [('draft', 'Brouillon'), ('active', 'En cours'), ('expired', 'Terminée'), ('cancelled', 'Annulée')],
        default='draft', tracking=True)
    charge_id = fields.Many2one('judo.charge', string='Appel de paiement', readonly=True, copy=False)
    amount_paid = fields.Monetary(related='charge_id.amount_paid', currency_field='currency_id')
    balance = fields.Monetary(related='charge_id.balance', currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    @api.depends('plan_id', 'member_id')
    def _compute_name(self):
        for rec in self:
            rec.name = f"{rec.plan_id.name or ''} - {rec.member_id.name or ''}".strip(' -')

    @api.depends('plan_id', 'start_date')
    def _compute_end_date(self):
        for rec in self:
            if rec.plan_id.plan_type == 'period' and rec.start_date:
                rec.end_date = rec.start_date + relativedelta(months=rec.plan_id.duration_months) - relativedelta(days=1)
            else:
                rec.end_date = False

    @api.depends('plan_id')
    def _compute_price(self):
        for rec in self:
            rec.price = rec.plan_id.price

    @api.depends('plan_id')
    def _compute_sessions_total(self):
        for rec in self:
            rec.sessions_total = rec.plan_id.sessions_count if rec.plan_id.plan_type == 'sessions' else 0

    @api.depends('attendance_ids.consumed', 'sessions_total', 'plan_type')
    def _compute_sessions(self):
        for rec in self:
            used = len(rec.attendance_ids.filtered('consumed'))
            rec.sessions_used = used
            rec.sessions_left = max(0, rec.sessions_total - used) if rec.plan_type == 'sessions' else 0

    @api.constrains('plan_id', 'member_id')
    def _check_company(self):
        for rec in self:
            if rec.plan_id.company_id != rec.member_id.company_id:
                raise ValidationError(_("La formule et l'adhérent doivent appartenir au même club."))

    def _refresh_state(self):
        """Termine (ou rouvre) automatiquement selon la date de fin ou les séances restantes."""
        today = fields.Date.today()
        for rec in self.filtered(lambda s: s.state in ('active', 'expired')):
            if rec.plan_type == 'period':
                new = 'active' if (not rec.end_date or rec.end_date >= today) else 'expired'
            else:
                new = 'active' if rec.sessions_left > 0 else 'expired'
            if new != rec.state:
                rec.state = new

    @api.model
    def _cron_refresh_states(self):
        self.search([('state', 'in', ('active', 'expired')), ('plan_type', '=', 'period')])._refresh_state()
        return True

    def action_confirm(self):
        for rec in self:
            if rec.state != 'draft':
                continue
            member = rec.member_id
            member.subscription_ids._refresh_state()
            others = member.subscription_ids.filtered(lambda s: s.id != rec.id and s.state == 'active')
            if others:
                raise UserError(_(
                    "%s a déjà une cotisation en cours (%s). Un seul abonnement peut être actif à la fois : "
                    "annulez-le ou attendez sa fin."
                ) % (member.name, others[0].name))
            rec.charge_id = self.env['judo.charge'].create({
                'name': _('Cotisation %s') % rec.plan_id.name,
                'member_id': member.id,
                'company_id': rec.company_id.id,
                'charge_type': 'subscription',
                'due_date': rec.start_date,
                'period': (_('Du %s au %s') % (rec.start_date.strftime('%d/%m/%Y'), rec.end_date.strftime('%d/%m/%Y'))
                           if rec.end_date else _('%s séances') % rec.sessions_total),
                'amount_due': rec.price,
            })
            rec.state = 'active'
            if member.is_monthly_payer:
                member.is_monthly_payer = False
                rec.message_post(body=_("La cotisation mensuelle automatique de %s est remplacée par cette cotisation.") % member.name)
        return True

    def action_cancel(self):
        self.write({'state': 'cancelled'})

    def action_set_draft(self):
        self.filtered(lambda s: s.state == 'cancelled').write({'state': 'draft'})


class JudoSession(models.Model):
    _name = 'judo.session'
    _description = 'Séance d’entraînement'
    _inherit = ['mail.thread']
    _order = 'date desc, id desc'

    name = fields.Char(string='Séance', required=True, default=lambda self: _('Séance'))
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    date = fields.Datetime(string='Date et heure', required=True, default=fields.Datetime.now)
    category_id = fields.Many2one('judo.category', string='Catégorie')
    coach = fields.Char(string='Entraîneur')
    state = fields.Selection([('draft', 'Préparation'), ('open', 'Appel en cours'), ('done', 'Terminée')],
                             default='open', tracking=True)
    attendance_ids = fields.One2many('judo.attendance', 'session_id', string='Présences')
    present_count = fields.Integer(string='Présents', compute='_compute_counts')
    uncovered_count = fields.Integer(string='Hors cotisation', compute='_compute_counts')

    @api.depends('attendance_ids.present', 'attendance_ids.uncovered')
    def _compute_counts(self):
        for rec in self:
            rec.present_count = len(rec.attendance_ids.filtered('present'))
            rec.uncovered_count = len(rec.attendance_ids.filtered(lambda a: a.present and a.uncovered))

    def action_load_members(self):
        """Charge la liste d'appel : adhérents actifs de la catégorie (ou de tout le club), absents par défaut."""
        Attendance = self.env['judo.attendance']
        for rec in self:
            domain = [('company_id', '=', rec.company_id.id), ('active', '=', True)]
            if rec.category_id:
                domain.append(('category_id', '=', rec.category_id.id))
            existing = rec.attendance_ids.mapped('member_id')
            for member in self.env['judo.member'].search(domain) - existing:
                Attendance.create({'session_id': rec.id, 'member_id': member.id, 'present': False})
        return True

    def action_open(self):
        self.write({'state': 'open'})

    def action_done(self):
        self.write({'state': 'done'})


class JudoAttendance(models.Model):
    _name = 'judo.attendance'
    _description = 'Présence à une séance'
    _order = 'session_id desc, member_id'

    session_id = fields.Many2one('judo.session', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='session_id.company_id', store=True, readonly=True)
    member_id = fields.Many2one('judo.member', string='Adhérent', required=True, ondelete='cascade')
    present = fields.Boolean(string='Présent')
    source = fields.Selection([('manual', 'Appel'), ('biometric', 'Biométrique')], default='manual')
    check_time = fields.Datetime(string='Heure de pointage')
    subscription_id = fields.Many2one('judo.subscription', string='Cotisation utilisée', readonly=True, ondelete='set null')
    consumed = fields.Boolean(string='Séance décomptée', readonly=True)
    uncovered = fields.Boolean(string='Hors cotisation', readonly=True,
                               help="Présence acceptée sans cotisation valide (périodique échue ou séances épuisées).")
    charge_id = fields.Many2one('judo.charge', string='Impayé généré', readonly=True, ondelete='set null')

    _sql_constraints = [('unique_member_session', 'unique(session_id, member_id)',
                         'Cet adhérent est déjà dans la liste d’appel de cette séance.')]

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered('present')._apply_presence()
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'present' in vals:
            self.filtered('present')._apply_presence()
            self.filtered(lambda a: not a.present)._revert_presence()
        return res

    def _apply_presence(self):
        for rec in self:
            if rec.subscription_id or rec.uncovered:
                continue
            day = (rec.check_time or rec.session_id.date or fields.Datetime.now()).date()
            sub = rec.member_id._get_active_subscription(day)
            if sub:
                vals = {'subscription_id': sub.id}
                if sub.plan_type == 'sessions':
                    vals['consumed'] = True
                rec.write(vals)
                sub._refresh_state()
            else:
                rec.uncovered = True
                rec._create_dropin_charge(day)

    def _create_dropin_charge(self, day):
        """Présence acceptée sans cotisation : un impayé apparaît dans les relances (si un prix de séance est défini)."""
        self.ensure_one()
        price = self.company_id.judo_session_price
        if price and price > 0:
            self.charge_id = self.env['judo.charge'].create({
                'name': _('Séance hors cotisation - %s') % day.strftime('%d/%m/%Y'),
                'member_id': self.member_id.id,
                'company_id': self.company_id.id,
                'charge_type': 'subscription',
                'due_date': day,
                'period': self.session_id.name,
                'amount_due': price,
            })

    def _revert_presence(self):
        for rec in self:
            sub = rec.subscription_id
            charge = rec.charge_id
            rec.write({'subscription_id': False, 'consumed': False, 'uncovered': False, 'charge_id': False,
                       'check_time': False})
            if charge and not charge.payment_ids:
                charge.unlink()
            if sub:
                sub._refresh_state()
