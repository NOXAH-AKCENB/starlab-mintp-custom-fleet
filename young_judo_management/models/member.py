from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError
from datetime import date
import base64
import calendar
import io
import re
import urllib.parse
import zipfile

GRADES = [
    ('white', 'Blanche'), ('yellow_white', 'Jaune-blanche'),
    ('yellow', 'Jaune'), ('yellow_orange', 'Jaune-orange'),
    ('orange', 'Orange'), ('orange_green', 'Orange-verte'),
    ('green', 'Verte'), ('green_blue', 'Verte-bleu'),
    ('blue', 'Bleue'), ('purple', 'Violette'),
    ('brown', 'Marron'), ('black', 'Noire')
]

MONTHS_FR = [
    (1, 'Janvier'), (2, 'Février'), (3, 'Mars'), (4, 'Avril'),
    (5, 'Mai'), (6, 'Juin'), (7, 'Juillet'), (8, 'Août'),
    (9, 'Septembre'), (10, 'Octobre'), (11, 'Novembre'), (12, 'Décembre')
]


def _fmt_fcfa(amount, symbol='FCFA'):
    val = float(amount or 0.0)
    sign = '-' if val < 0 else ''
    abs_val = abs(val)
    int_part = int(round(abs_val))
    formatted_int = '{:,}'.format(int_part).replace(',', '.')
    return f"{sign}{formatted_int} {symbol or 'FCFA'}"


def wa_number(raw, country_code='237'):
    """Normalise un numéro de téléphone pour un lien wa.me (indicatif Cameroun par défaut)."""
    raw = (raw or '').strip()
    digits = re.sub(r'\D', '', raw)
    if not digits:
        return ''
    if raw.startswith('+'):
        return digits
    if digits.startswith('00'):
        return digits[2:]
    if len(digits) <= 9:
        return f"{country_code}{digits}"
    return digits


def wa_url(raw_phone, text, country_code='237'):
    number = wa_number(raw_phone, country_code)
    if not number:
        raise UserError(_("Aucun numéro de téléphone n'est renseigné pour cette relance."))
    return f"https://wa.me/{number}?text={urllib.parse.quote(text)}"


def age_category(birth_date, year):
    """Catégorie d'âge indicative (âge atteint dans l'année de la saison)."""
    if not birth_date:
        return ''
    age = year - birth_date.year
    if age <= 5:
        return 'BABY JUDO'
    if age <= 7:
        return 'ATHLÈTE MINI-POUSSIN'
    if age <= 9:
        return 'ATHLÈTE POUSSIN'
    if age <= 11:
        return 'ATHLÈTE BENJAMIN'
    if age <= 13:
        return 'ATHLÈTE MINIME'
    if age <= 16:
        return 'ATHLÈTE CADET'
    if age <= 19:
        return 'ATHLÈTE JUNIOR'
    return 'ATHLÈTE SENIOR'


class JudoCategory(models.Model):
    _name = 'judo.category'
    _description = 'Catégorie d’adhérent'
    _order = 'sequence, name'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', string='Société', default=False)
    sequence = fields.Integer(default=10)
    description = fields.Text()


class JudoFamily(models.Model):
    _name = 'judo.family'
    _description = 'Famille d’adhérents'
    _order = 'name'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    responsible_id = fields.Many2one('res.partner', string='Parent / responsable')
    phone = fields.Char()
    email = fields.Char()
    address = fields.Char()
    member_ids = fields.One2many('judo.member', 'family_id', string='Adhérents')
    member_count = fields.Integer(compute='_compute_member_count')
    total_due = fields.Monetary(compute='_compute_balances', currency_field='currency_id')
    total_paid = fields.Monetary(compute='_compute_balances', currency_field='currency_id')
    total_balance = fields.Monetary(string='Reste à payer', compute='_compute_balances', currency_field='currency_id')
    total_reminder_due = fields.Monetary(string='Montant total à relancer', compute='_compute_reminder_total', currency_field='currency_id')
    family_payment_count = fields.Integer(compute='_compute_family_payment_count')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    def action_print_reminder(self):
        self.ensure_one()
        return self.env.ref('young_judo_management.action_report_family_reminder').report_action(self)

    def _compute_reminder_total(self):
        for rec in self:
            rec.total_reminder_due = sum(rec.member_ids.filtered('active').mapped('total_reminder_due'))

    def _compute_family_payment_count(self):
        data = self.env['judo.family.payment']._read_group(
            [('family_id', 'in', self.ids)], ['family_id'], ['__count'])
        counts = {fam.id: cnt for fam, cnt in data}
        for rec in self:
            rec.family_payment_count = counts.get(rec.id, 0)

    def action_new_family_payment(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Paiement famille'),
            'res_model': 'judo.family.payment',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_family_id': self.id,
                'default_amount': self.total_reminder_due,
            },
        }

    def action_view_family_payments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Paiements famille'),
            'res_model': 'judo.family.payment', 'view_mode': 'tree,form',
            'domain': [('family_id', '=', self.id)],
        }

    def action_whatsapp_reminder(self):
        self.ensure_one()
        info_lines = []
        for member in self.member_ids.filtered('active'):
            info = member.get_reminder_lines()
            if info['lines']:
                info_lines.append(f"- {member.name} : {info['total_due_fmt']}")
        if not info_lines:
            raise UserError(_("Cette famille n'a aucun impayé à relancer."))
        text = _("Bonjour, voici la situation de paiement de votre famille au %s :\n%s\nTotal : %s\nMerci. %s") % (
            fields.Date.today().strftime('%d/%m/%Y'), '\n'.join(info_lines),
            _fmt_fcfa(self.total_reminder_due, self.currency_id.symbol or 'FCFA'), self.company_id.name)
        code = self.company_id.country_id.phone_code or 237
        phone = self.phone or self.responsible_id.mobile or self.responsible_id.phone
        return {'type': 'ir.actions.act_url', 'url': wa_url(phone, text, str(code)), 'target': 'new'}

    @api.depends('member_ids')
    def _compute_member_count(self):
        for rec in self:
            rec.member_count = len(rec.member_ids)

    @api.depends('member_ids.charge_ids.amount_due', 'member_ids.charge_ids.amount_paid')
    def _compute_balances(self):
        for rec in self:
            rec.total_due = sum(rec.member_ids.mapped('charge_ids.amount_due'))
            rec.total_paid = sum(rec.member_ids.mapped('charge_ids.amount_paid'))
            rec.total_balance = rec.total_due - rec.total_paid


class JudoMember(models.Model):
    _name = 'judo.member'
    _description = 'Adhérent du club'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    first_name = fields.Char(string='Prénom', required=True, tracking=True)
    last_name = fields.Char(string='Nom', required=True, tracking=True)
    photo = fields.Image(max_width=1024, max_height=1024)
    birth_date = fields.Date(string='Date de naissance')
    gender = fields.Selection([('male', 'Masculin'), ('female', 'Féminin'), ('other', 'Autre')], string='Sexe')
    phone = fields.Char(string='Téléphone')
    email = fields.Char(string='Email')
    street = fields.Char(string='Adresse')
    neighborhood = fields.Char(string='Quartier')
    city = fields.Char(string='Ville', default='Yaoundé')
    join_date = fields.Date(string="Date d'adhésion", default=fields.Date.context_today, required=True, tracking=True)
    parent_name = fields.Char(string='Nom du parent')
    parent_phone = fields.Char(string='Téléphone du parent')
    parent_id = fields.Many2one('res.partner', string='Parent / contact')
    family_id = fields.Many2one('judo.family', string='Famille', tracking=True)
    category_id = fields.Many2one('judo.category', string='Catégorie', tracking=True,
                                  default=lambda self: self._default_category())
    current_grade = fields.Selection(GRADES, string='Grade actuel', default='white', tracking=True)
    is_monthly_payer = fields.Boolean(string='Soumis à cotisation mensuelle', default=True, tracking=True, help="Décochez si l'adhérent fait partie de l'effectif sans cotisation mensuelle (uniquement licences, passages de grade, compétitions, etc.).")
    monthly_fee = fields.Monetary(string='Cotisation mensuelle', currency_field='currency_id', default=0.0, tracking=True, help="Montant mensuel à payer par l'adhérent avant le 10 de chaque mois.")
    active = fields.Boolean(default=True)
    notes = fields.Text(string='Notes')
    charge_ids = fields.One2many('judo.charge', 'member_id', string='Appels de paiement')
    payment_ids = fields.One2many('judo.payment', 'member_id', string='Paiements')
    total_due = fields.Monetary(string='Total dû', compute='_compute_finance', store=True, currency_field='currency_id')
    total_paid = fields.Monetary(string='Total payé', compute='_compute_finance', store=True, currency_field='currency_id')
    balance = fields.Monetary(string='Solde restant', compute='_compute_finance', store=True, currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    # Suivi relance, mois impayés et montant total dû
    situation_year = fields.Integer(string='Année de suivi', default=lambda self: fields.Date.today().year)
    monthly_status_html = fields.Html(string='Situation annuelle (Janvier - Décembre)', compute='_compute_monthly_status')
    monthly_status_data = fields.Json(string='Situation annuelle (cases cliquables)', compute='_compute_monthly_status')
    skipped_month_ids = fields.One2many('judo.member.month.skip', 'member_id', string='Mois non consommés (saisis à la main)')
    is_to_remind = fields.Boolean(string='À relancer', compute='_compute_is_to_remind', search='_search_is_to_remind')
    unpaid_months_summary = fields.Char(string='Mois / Frais impayés', compute='_compute_is_to_remind')
    total_reminder_due = fields.Monetary(string='Montant total dû (Relance)', compute='_compute_is_to_remind', currency_field='currency_id')

    # Suivi des licences sportives annuelles (01/01 - 31/12)
    license_line_ids = fields.One2many('judo.license.holder', 'member_id', string='Sessions / Licences')
    is_licensed_current_year = fields.Boolean(string='Licencié (Année en cours)', compute='_compute_license_status', store=True)
    current_license_status = fields.Selection(
        [('licensed', 'Licencié'), ('unlicensed', 'Non licencié')],
        string='Statut de licence',
        compute='_compute_license_status',
        store=True
    )
    current_license_number = fields.Char(string='N° Licence active', compute='_compute_license_status', store=True)
    current_license_validity = fields.Char(string='Validité licence', compute='_compute_license_status', store=True)

    # Cotisations (abonnements) et séances
    biometric_id = fields.Char(
        string='Identifiant biométrique', copy=False,
        help="Numéro de l'adhérent dans le terminal de pointage (empreinte, visage…). Unique par club.")
    subscription_ids = fields.One2many('judo.subscription', 'member_id', string='Cotisations (abonnements)')
    attendance_ids = fields.One2many('judo.attendance', 'member_id', string='Présences')
    current_subscription_id = fields.Many2one('judo.subscription', string='Cotisation en cours',
                                               compute='_compute_current_subscription')
    sessions_left = fields.Integer(string='Séances restantes', compute='_compute_current_subscription')
    uncovered_sessions = fields.Integer(string='Séances hors cotisation', compute='_compute_current_subscription')

    _sql_constraints = [
        ('unique_biometric_company', 'unique(company_id, biometric_id)',
         'Cet identifiant biométrique est déjà utilisé dans ce club.'),
    ]

    def _get_active_subscription(self, on_date=None):
        """Cotisation utilisable à cette date : périodique non échue, ou à séances avec solde."""
        self.ensure_one()
        on_date = on_date or fields.Date.today()
        for sub in self.subscription_ids.filtered(lambda s: s.state == 'active').sorted('start_date', reverse=True):
            if sub.start_date and sub.start_date > on_date:
                continue
            if sub.plan_type == 'period':
                if not sub.end_date or sub.end_date >= on_date:
                    return sub
            elif sub.sessions_left > 0:
                return sub
        return self.env['judo.subscription']

    @api.depends('subscription_ids.state', 'subscription_ids.sessions_left', 'attendance_ids.uncovered')
    def _compute_current_subscription(self):
        for rec in self:
            sub = rec._get_active_subscription()
            rec.current_subscription_id = sub
            rec.sessions_left = sub.sessions_left if sub.plan_type == 'sessions' else 0
            rec.uncovered_sessions = len(rec.attendance_ids.filtered(lambda a: a.present and a.uncovered))

    athlete_status = fields.Char(
        string='Statut sportif (carte)', compute='_compute_athlete_status', store=True, readonly=False,
        help="Libellé imprimé sur la carte de licence (ex. ATHLÈTE MINIME). Calculé d'après l'âge, modifiable.")

    @api.depends('birth_date')
    def _compute_athlete_status(self):
        year = fields.Date.today().year
        for rec in self:
            rec.athlete_status = age_category(rec.birth_date, year)

    @api.model
    def _default_category(self):
        """Une secrétaire qui gère une seule catégorie la retrouve par défaut sur ses nouveaux adhérents."""
        cats = self.env.user.judo_category_ids
        return cats.id if len(cats) == 1 else False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        today = fields.Date.today()
        for rec in records:
            # Cotisation du mois créée dès l'inscription : la relance est prête à l'envoi.
            rec._ensure_month_charge(today.year, today.month)
        return records

    def write(self, vals):
        res = super().write(vals)
        if {'monthly_fee', 'is_monthly_payer', 'join_date', 'active'} & set(vals):
            today = fields.Date.today()
            for rec in self:
                rec._ensure_month_charge(today.year, today.month)
        return res

    def _ensure_pending_month_charges(self):
        """Matérialise les appels mensuels manquants de l'année en cours (jusqu'au mois courant),
        seulement pour les mois consommés (au moins une présence) : les autres ne sont pas dus."""
        today = fields.Date.today()
        for rec in self:
            consumed = rec._consumed_months()
            for m in range(1, today.month + 1):
                if (today.year, m) in consumed:
                    rec._ensure_month_charge(today.year, m)

    def action_whatsapp_reminder(self):
        self.ensure_one()
        info = self.get_reminder_lines()
        if not info['lines']:
            raise UserError(_("Cet adhérent n'a aucun impayé à relancer."))
        details = '\n'.join(f"- {ln['label']} : {ln['balance_fmt']}" for ln in info['lines'])
        text = _("Bonjour, rappel de paiement pour %s :\n%s\nTotal à régler : %s\nMerci. %s") % (
            self.name, details, info['total_due_fmt'], self.company_id.name)
        code = self.company_id.country_id.phone_code or 237
        phone = self.parent_phone or self.phone or self.family_id.phone
        return {'type': 'ir.actions.act_url', 'url': wa_url(phone, text, str(code)), 'target': 'new'}

    def action_zip_reminders(self):
        """Génère un PDF de relance par adhérent, regroupés dans un ZIP (pour envoi WhatsApp)."""
        if not self:
            raise UserError(_('Sélectionnez au moins un adhérent.'))
        today = fields.Date.today()
        report = self.env.ref('young_judo_management.action_report_member_reminder')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for rec in self:
                rec._ensure_month_charge(today.year, today.month)
                pdf, _fmt = report._render_qweb_pdf(report.report_name, [rec.id])
                safe = re.sub(r'[^\w\-]+', '_', rec.name or 'adherent')
                zf.writestr(f"Relance_{safe}.pdf", pdf)
        att = self.env['ir.attachment'].create({
            'name': f"Relances_{today.strftime('%Y-%m')}.zip",
            'type': 'binary',
            'datas': base64.b64encode(buf.getvalue()),
            'mimetype': 'application/zip',
        })
        return {'type': 'ir.actions.act_url', 'url': f"/web/content/{att.id}?download=true", 'target': 'self'}

    def action_print_license_card(self):
        self.ensure_one()
        cur_year = fields.Date.today().year
        holder = self.license_line_ids.filtered(
            lambda h: h.session_year == cur_year and (h.state == 'active' or h.payment_ok)
        ).sorted('id', reverse=True)[:1]
        if not holder:
            raise UserError(_("%s n'a pas de licence payée pour %s : la carte ne peut pas être éditée.") % (self.name, cur_year))
        return holder.action_print_license_card()

    @api.depends(
        'license_line_ids.state',
        'license_line_ids.session_year',
        'license_line_ids.license_number',
        'license_line_ids.charge_id.state',
        'license_line_ids.charge_id.balance'
    )
    def _compute_license_status(self):
        today = fields.Date.today()
        cur_year = today.year
        for rec in self:
            valid_holders = rec.license_line_ids.filtered(
                lambda h: h.session_year == cur_year and (h.state == 'active' or h.payment_ok)
            )
            if valid_holders:
                best = valid_holders.sorted(key=lambda h: h.id, reverse=True)[0]
                rec.is_licensed_current_year = True
                rec.current_license_status = 'licensed'
                rec.current_license_number = best.license_number or f"LIC-{cur_year}-{rec.id:04d}"
                rec.current_license_validity = f"01/01/{cur_year} au 31/12/{cur_year}"
            else:
                rec.is_licensed_current_year = False
                rec.current_license_status = 'unlicensed'
                rec.current_license_number = False
                rec.current_license_validity = f"Non licencié en {cur_year}"

    def action_open_license_subscription(self):
        self.ensure_one()
        yr = fields.Date.today().year
        session = self.env['judo.license.session'].search([
            ('company_id', '=', self.company_id.id),
            ('session_year', '=', yr),
        ], limit=1)
        if not session:
            session = self.env['judo.license.session'].create({
                'name': _('Olympiade / Licences %s') % yr,
                'company_id': self.company_id.id,
                'session_year': yr,
                'fee_amount': 0.0,
            })
        existing = session.holder_ids.filtered(lambda h: h.member_id.id == self.id)
        if not existing:
            self.env['judo.license.holder'].create({
                'session_id': session.id,
                'member_id': self.id,
            })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Session de licence %s') % yr,
            'res_model': 'judo.license.session',
            'view_mode': 'form',
            'res_id': session.id,
            'target': 'current',
        }

    @api.depends('first_name', 'last_name')
    def _compute_name(self):
        for rec in self:
            rec.name = ((rec.first_name or '') + ' ' + (rec.last_name or '')).strip()

    @api.depends('charge_ids.amount_due', 'charge_ids.amount_paid')
    def _compute_finance(self):
        for rec in self:
            rec.total_due = sum(rec.charge_ids.mapped('amount_due'))
            rec.total_paid = sum(rec.charge_ids.mapped('amount_paid'))
            rec.balance = rec.total_due - rec.total_paid

    def _is_month_eligible_for_member(self, year, month):
        """Retourne True si le mois/année est éligible à la cotisation selon la date d'inscription et le statut mensuel."""
        self.ensure_one()
        if not self.is_monthly_payer:
            return False
        if not self.join_date:
            return True
        if year < self.join_date.year:
            return False
        if year == self.join_date.year and month < self.join_date.month:
            return False
        return True

    def get_allowed_monthly_periods(self):
        """Retourne la liste triée de tuples (year, month, label) à partir du mois d'inscription jusqu'à l'année en cours + mois suivant."""
        self.ensure_one()
        today = fields.Date.today()
        month_names = dict(MONTHS_FR)
        start_y = self.join_date.year if self.join_date else today.year
        start_m = self.join_date.month if self.join_date else 1

        # Permettre les mois de start_y/start_m jusqu'à la fin de l'année courante (et l'année prochaine si décembre)
        end_y = today.year + 1 if today.month == 12 else today.year
        periods = []
        y, m = start_y, start_m
        while (y < end_y) or (y == end_y and m <= 12):
            # Exclure les mois passés de l'année d'inscription antérieurs à join_date.month
            if self._is_month_eligible_for_member(y, m):
                periods.append((y, m, f"{month_names[m]} {y}"))
            if m == 12:
                y += 1
                m = 1
            else:
                m += 1
        return periods

    def _consumed_months(self):
        """Ensemble {(année, mois)} où l'adhérent a été présent à au moins une séance.
        Un mois sans présence ni versement n'est pas dû : il n'a rien consommé."""
        self.ensure_one()
        months = set()
        for att in self.sudo().attendance_ids.filtered('present'):
            d = att.session_id.date
            if d:
                months.add((d.year, d.month))
        # Un mois marqué « non consommé » à la main n'est pas dû, même avec des présences.
        months -= self._manual_skipped_months()
        return months

    def _manual_skipped_months(self):
        """Ensemble {(année, mois)} marqués « non consommé » à la main sur la fiche."""
        self.ensure_one()
        return {(s.year, int(s.month)) for s in self.sudo().skipped_month_ids}

    def action_toggle_month_skip(self, year, month):
        """Marque (ou démarque) un mois « non consommé » : appelé par un clic sur la case du mois.

        Retourne True si le mois est maintenant non consommé. Un mois déjà payé (en tout ou partie)
        ne peut pas être modifié.
        """
        self.ensure_one()
        year, month = int(year), int(month)
        if not 1 <= month <= 12:
            raise UserError(_('Mois invalide.'))
        if not self._is_month_eligible_for_member(year, month):
            raise UserError(_("Ce mois n'est pas concerné par la cotisation de cet adhérent (avant l'inscription ou hors cotisation mensuelle)."))
        paid = self.charge_ids.filtered(
            lambda c: c.charge_type == 'monthly' and c.period_year == year and c.period_month == str(month) and c.amount_paid > 0)
        if paid:
            raise UserError(_('Ce mois a déjà reçu un paiement : il ne peut plus être déclaré non consommé.'))
        skip = self.skipped_month_ids.filtered(lambda s: s.year == year and int(s.month) == month)
        if skip:
            skip.unlink()
            return False
        self.env['judo.member.month.skip'].create({'member_id': self.id, 'year': year, 'month': str(month)})
        return True

    def get_reminder_lines(self):
        """Construit la liste détaillée des mois impayés / à régler et autres frais dus avec leurs montants."""
        self.ensure_one()
        consumed = self._consumed_months()
        today = fields.Date.today()
        month_names = dict(MONTHS_FR)
        sym = self.currency_id.symbol or 'FCFA'
        deadline_str = f"10 {month_names[today.month].lower()} {today.year}"
        lines = []
        seen_monthly = set()

        # 1. Appels de paiement existants avec solde restant > 0 (en filtrant les cotisations mensuelles antérieures à l'inscription)
        unpaid_charges = self.charge_ids.filtered(lambda c: c.balance > 0).sorted(key=lambda c: (c.period_year or 9999, int(c.period_month or 0), c.due_date or today, c.id))
        for c in unpaid_charges:
            if c.charge_type == 'monthly' and c.period_year and c.period_month:
                m_int = int(c.period_month)
                if not self._is_month_eligible_for_member(c.period_year, m_int):
                    continue
                seen_monthly.add((c.period_year, m_int))
                if c.amount_paid <= 0 and (c.period_year, m_int) not in consumed:
                    continue  # mois ni consommé ni payé : rien n'est dû
                period_label = c.period or f"{month_names.get(m_int, '')} {c.period_year}"
                lines.append({
                    'label': f"Cotisation {period_label}",
                    'period': period_label,
                    'status': 'Impayé / En retard' if (c.due_date and c.due_date < today) else f"À régler avant le {deadline_str}",
                    'amount_due': c.amount_due,
                    'amount_paid': c.amount_paid,
                    'balance': c.balance,
                    'amount_due_fmt': _fmt_fcfa(c.amount_due, sym),
                    'amount_paid_fmt': _fmt_fcfa(c.amount_paid, sym),
                    'balance_fmt': _fmt_fcfa(c.balance, sym),
                })
            else:
                period_label = c.period or (c.due_date.strftime('%d/%m/%Y') if c.due_date else '-')
                lines.append({
                    'label': c.name,
                    'period': period_label,
                    'status': 'En retard' if (c.due_date and c.due_date < today) else 'À régler',
                    'amount_due': c.amount_due,
                    'amount_paid': c.amount_paid,
                    'balance': c.balance,
                    'amount_due_fmt': _fmt_fcfa(c.amount_due, sym),
                    'amount_paid_fmt': _fmt_fcfa(c.amount_paid, sym),
                    'balance_fmt': _fmt_fcfa(c.balance, sym),
                })

        # 2. Mois éligibles de l'année courante (de la date d'inscription jusqu'au mois courant) sans appel généré ou non encore payés
        if self.monthly_fee > 0:
            for m in range(1, today.month + 1):
                if not self._is_month_eligible_for_member(today.year, m):
                    continue
                if (today.year, m) in seen_monthly or (today.year, m) not in consumed:
                    continue
                existing_charges = self.charge_ids.filtered(
                    lambda c: c.charge_type == 'monthly' and c.period_year == today.year and c.period_month == str(m)
                )
                if not existing_charges:
                    period_label = f"{month_names[m]} {today.year}"
                    is_current = (m == today.month)
                    lines.append({
                        'label': f"Cotisation {period_label}",
                        'period': period_label,
                        'status': f"À régler avant le {deadline_str}" if is_current else "Impayé / En retard",
                        'amount_due': self.monthly_fee,
                        'amount_paid': 0.0,
                        'balance': self.monthly_fee,
                        'amount_due_fmt': _fmt_fcfa(self.monthly_fee, sym),
                        'amount_paid_fmt': _fmt_fcfa(0.0, sym),
                        'balance_fmt': _fmt_fcfa(self.monthly_fee, sym),
                    })

        total_due = sum(line['balance'] for line in lines)
        return {
            'lines': lines,
            'total_due': total_due,
            'total_due_fmt': _fmt_fcfa(total_due, sym),
            'deadline_str': deadline_str,
            'current_month_label': f"{month_names[today.month]} {today.year}",
        }

    def _get_month_status_for_year(self, year):
        """Retourne un dict {1..12: 'paid'|'partial'|'unpaid'|'due_soon'|'future'|'na'}"""
        self.ensure_one()
        today = fields.Date.today()
        consumed = self._consumed_months()
        charges = self.charge_ids.filtered(lambda c: c.charge_type == 'monthly' and c.period_year == year)
        by_month = {}
        for c in charges:
            if c.period_month:
                m_int = int(c.period_month)
                by_month.setdefault(m_int, []).append(c)

        manual = {mm for (yy, mm) in self._manual_skipped_months() if yy == year}
        result = {}
        for m, _label in MONTHS_FR:
            if not self._is_month_eligible_for_member(year, m):
                result[m] = 'na'
                continue

            if m in manual and not any(c.amount_paid > 0 for c in by_month.get(m, [])):
                result[m] = 'unused'
                continue

            if m in by_month:
                m_charges = by_month[m]
                if all(c.state == 'paid' for c in m_charges):
                    result[m] = 'paid'
                elif any(c.state == 'partial' or c.amount_paid > 0 for c in m_charges):
                    result[m] = 'partial'
                else:
                    result[m] = 'unpaid' if (year, m) in consumed else 'unused'
            else:
                if year < today.year or (year == today.year and m < today.month):
                    if self.monthly_fee <= 0:
                        result[m] = 'na'
                    else:
                        result[m] = 'unpaid' if (year, m) in consumed else 'unused'
                elif year == today.year and m == today.month:
                    if self.monthly_fee > 0 and today.day >= 1:
                        if (year, m) not in consumed:
                            result[m] = 'unused'
                        else:
                            result[m] = 'due_soon' if today.day <= 10 else 'unpaid'
                    else:
                        result[m] = 'future'
                else:
                    result[m] = 'future'
        return result

    @api.depends('situation_year', 'charge_ids.state', 'charge_ids.period_month', 'charge_ids.period_year', 'monthly_fee', 'join_date', 'attendance_ids.present', 'skipped_month_ids.year', 'skipped_month_ids.month')
    def _compute_monthly_status(self):
        for rec in self:
            year = rec.situation_year or fields.Date.today().year
            statuses = rec._get_month_status_for_year(year)
            manual = {mm for (yy, mm) in rec._manual_skipped_months() if yy == year} if rec.id else set()
            cards = []
            data_months = []
            for m, label in MONTHS_FR:
                st = statuses.get(m, 'na')
                if st == 'paid':
                    bg, color, badge, icon = '#d4edda', '#155724', 'Payé', '✓'
                elif st == 'partial':
                    bg, color, badge, icon = '#fff3cd', '#856404', 'Partiel', '◐'
                elif st == 'unpaid':
                    bg, color, badge, icon = '#f8d7da', '#721c24', 'Impayé', '✕'
                elif st == 'due_soon':
                    bg, color, badge, icon = '#ffe5d0', '#984c0c', 'Avant le 10', '!'
                elif st == 'unused':
                    bg, color, badge, icon = '#f1f3f5', '#6c757d', 'Non consommé', '○'
                elif st == 'future':
                    bg, color, badge, icon = '#e9ecef', '#495057', 'À venir', '•'
                else:
                    bg, color, badge, icon = '#f8f9fa', '#adb5bd', 'Non inscrit', '-'

                data_months.append({
                    'month': m, 'label': label, 'status': st, 'badge': badge, 'icon': icon,
                    'bg': bg, 'color': color, 'manual': m in manual,
                    'clickable': st not in ('na', 'paid', 'partial') and bool(rec.id),
                })
                cards.append(f"""
                    <div style="background:{bg}; color:{color}; border:1px solid {color}40; border-radius:8px; padding:10px 6px; text-align:center; box-shadow:0 1px 2px rgba(0,0,0,0.05);">
                        <div style="font-weight:700; font-size:13px; margin-bottom:4px;">{label}</div>
                        <div style="font-size:12px; font-weight:600;">{icon} {badge}</div>
                    </div>
                """)
            legend = """
                <div style="display:flex; flex-wrap:wrap; gap:12px; margin-bottom:10px; font-size:12px;">
                    <span><strong style="color:#155724;">■ Payé</strong></span>
                    <span><strong style="color:#856404;">■ Paiement partiel</strong></span>
                    <span><strong style="color:#984c0c;">■ En cours (avant le 10)</strong></span>
                    <span><strong style="color:#721c24;">■ Impayé / En retard</strong></span>
                    <span><strong style="color:#6c757d;">■ Non consommé (rien dû)</strong></span>
                    <span><strong style="color:#495057;">■ À venir</strong></span>
                    <span><strong style="color:#adb5bd;">■ Non inscrit</strong></span>
                </div>
            """
            grid = f'<div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(100px, 1fr)); gap:8px;">{"".join(cards)}</div>'
            rec.monthly_status_html = legend + grid
            rec.monthly_status_data = {'year': year, 'months': data_months}

    @api.depends('charge_ids.state', 'charge_ids.balance', 'charge_ids.period_month', 'charge_ids.period_year', 'monthly_fee', 'join_date', 'active', 'currency_id', 'attendance_ids.present')
    def _compute_is_to_remind(self):
        for rec in self:
            if not rec.active:
                rec.is_to_remind = False
                rec.unpaid_months_summary = ''
                rec.total_reminder_due = 0.0
                continue

            info = rec.get_reminder_lines()
            lines = info['lines']
            rec.total_reminder_due = info['total_due']
            rec.is_to_remind = bool(lines)
            rec.unpaid_months_summary = ' | '.join(
                [f"{ln['label']} ({ln['balance_fmt']})" for ln in lines]
            )

    def _search_is_to_remind(self, operator, value):
        members = self.search([])
        matching = members.filtered(lambda m: m.is_to_remind == bool(value))
        return [('id', 'in', matching.ids)]

    def _ensure_month_charge(self, year, month):
        """Crée l'appel de cotisation du mois/année pour l'adhérent s'il est éligible et absent."""
        self.ensure_one()
        if not self.active or not self.is_monthly_payer or self.monthly_fee <= 0:
            return False
        if not self._is_month_eligible_for_member(year, month):
            return False
        existing = self.charge_ids.filtered(
            lambda c: c.charge_type == 'monthly' and c.period_year == year and c.period_month == str(month)
        )
        if existing:
            return existing[0]
        month_names = dict(MONTHS_FR)
        last_day = calendar.monthrange(year, month)[1]
        due_date = date(year, month, min(10, last_day))
        return self.env['judo.charge'].create({
            'name': f"Cotisation {month_names[month]} {year}",
            'member_id': self.id,
            'company_id': self.company_id.id,
            'charge_type': 'monthly',
            'period_month': str(month),
            'period_year': year,
            'period': f"{month_names[month]} {year}",
            'due_date': due_date,
            'amount_due': self.monthly_fee,
        })

    def action_generate_current_month_charge(self):
        """Génère l'appel de cotisation du mois en cours pour les adhérents sélectionnés si absent."""
        today = fields.Date.today()
        for rec in self:
            rec._ensure_month_charge(today.year, today.month)
        return True

    @api.model
    def _cron_prepare_monthly_reminders(self):
        """Tâche planifiée (exécutée chaque 1er du mois) : prépare les appels de cotisation et relances du mois."""
        today = fields.Date.today()
        members = self.search([('active', '=', True), ('is_monthly_payer', '=', True), ('monthly_fee', '>', 0)])
        for member in members:
            member._ensure_month_charge(today.year, today.month)
        # Le statut « licencié » dépend de l'année : le recalculer (notamment au 1er janvier).
        self.search([])._compute_license_status()
        return True

    @api.constrains('family_id', 'company_id')
    def _check_family_company(self):
        for rec in self:
            if rec.family_id and rec.family_id.company_id != rec.company_id:
                raise ValidationError(_('La famille et l’adhérent doivent appartenir au même club.'))

    @api.constrains('birth_date', 'join_date')
    def _check_dates(self):
        for rec in self:
            if rec.birth_date and rec.join_date and rec.birth_date > rec.join_date:
                raise ValidationError(_("La date de naissance doit être antérieure à la date d'adhésion."))

    def action_print_reminder(self):
        today = fields.Date.today()
        for rec in self:
            rec._ensure_month_charge(today.year, today.month)
        return self.env.ref('young_judo_management.action_report_member_reminder').report_action(self)

    def action_print_card(self):
        self.ensure_one()
        return self.env.ref('young_judo_management.action_report_member_card').report_action(self)

    def action_quick_pay(self):
        self.ensure_one()
        today = fields.Date.today()
        default_month = str(today.month)
        default_year = today.year
        if self.join_date:
            if (self.join_date.year > today.year) or (self.join_date.year == today.year and self.join_date.month > today.month):
                default_month = str(self.join_date.month)
                default_year = self.join_date.year
        return {
            'type': 'ir.actions.act_window',
            'name': _('Enregistrer un paiement'),
            'res_model': 'judo.payment',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_member_id': self.id,
                'default_company_id': self.company_id.id,
                'default_payment_reason': 'monthly',
                'default_period_month': default_month,
                'default_period_year': default_year,
                'default_amount': self.monthly_fee,
            }
        }

    def action_view_charges(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Appels de paiement'),
            'res_model': 'judo.charge', 'view_mode': 'tree,form',
            'domain': [('member_id', '=', self.id)]
        }

    def action_view_payments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Paiements'),
            'res_model': 'judo.payment', 'view_mode': 'tree,form',
            'domain': [('member_id', '=', self.id)]
        }
