from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from datetime import date
import base64
import calendar
import logging
import urllib.parse

from odoo.tools.image import image_data_uri
from odoo.tools.misc import file_open

_logger = logging.getLogger(__name__)

from .finance import MONTH_SELECTION
from .member import MONTHS_FR


def _static_data_uri(filename):
    """Image du dossier static/img du module, en data URI (wkhtmltopdf n'a alors rien à télécharger)."""
    try:
        with file_open('young_judo_management/static/img/%s' % filename, 'rb') as f:
            return 'data:image/jpeg;base64,%s' % base64.b64encode(f.read()).decode()
    except (OSError, ValueError):
        return ''


def _fit_pt(text, width_mm, max_pt, em_ratio):
    """Taille de police (pt) pour que le texte tienne sur width_mm (largeur moyenne d'un caractère = em_ratio em)."""
    n = len(text or '')
    if not n:
        return max_pt
    pt = width_mm / (n * em_ratio * 0.3528)
    return round(max(4.5, min(max_pt, pt)), 2)


class JudoLicenseSession(models.Model):
    _name = 'judo.license.session'
    _description = 'Session / Olympiade de licences sportives'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'session_year desc, id desc'

    name = fields.Char(string='Nom de la session / olympiade', required=True, default=lambda self: _('Olympiade / Licences %s') % fields.Date.today().year, tracking=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    session_year = fields.Integer(string='Année olympique / saison', required=True, default=lambda self: fields.Date.today().year, tracking=True)
    date_from = fields.Date(string='Début de validité', compute='_compute_dates', store=True, readonly=False)
    date_to = fields.Date(string='Fin de validité', compute='_compute_dates', store=True, readonly=False)
    fee_amount = fields.Monetary(string='Montant de la licence', currency_field='currency_id', required=True, default=0.0, tracking=True)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    state = fields.Selection([
        ('draft', 'Préparation'),
        ('open', 'En cours'),
        ('done', 'Clôturée'),
        ('archived', 'Archivée')
    ], string='État', default='draft', tracking=True)
    holder_ids = fields.One2many('judo.license.holder', 'session_id', string='Adhérents licenciés / inscrits')
    holder_count = fields.Integer(string='Nombre d’adhérents', compute='_compute_holder_stats', store=True)
    licensed_count = fields.Integer(string='Licences actives', compute='_compute_holder_stats', store=True)
    total_expected = fields.Monetary(string='Total prévisionnel', compute='_compute_holder_stats', store=True, currency_field='currency_id')
    total_collected = fields.Monetary(string='Total encaissé', compute='_compute_holder_stats', store=True, currency_field='currency_id')
    notes = fields.Text(string='Observations')

    @api.depends('session_year')
    def _compute_dates(self):
        for rec in self:
            yr = rec.session_year or fields.Date.today().year
            rec.date_from = date(yr, 1, 1)
            rec.date_to = date(yr, 12, 31)

    @api.constrains('session_year', 'date_from', 'date_to')
    def _check_annual_period(self):
        for rec in self:
            if not rec.session_year or rec.session_year < 1900 or rec.session_year > 2100:
                raise ValidationError(_('Veuillez renseigner une année valide pour la session de licence.'))
            expected_start = date(rec.session_year, 1, 1)
            expected_end = date(rec.session_year, 12, 31)
            if rec.date_from != expected_start or rec.date_to != expected_end:
                raise ValidationError(_(
                    'Une session / olympiade de licence est valable 1 an du 1er janvier (%s) au 31 décembre (%s).'
                ) % (expected_start.strftime('%d/%m/%Y'), expected_end.strftime('%d/%m/%Y')))

    @api.depends('holder_ids.state', 'holder_ids.charge_id.amount_paid', 'fee_amount', 'holder_ids.member_id')
    def _compute_holder_stats(self):
        for rec in self:
            # sudo : ces totaux sont stockés, ils doivent couvrir toutes les catégories
            # même quand l'utilisateur qui déclenche le calcul n'en voit qu'une.
            holders = rec.sudo().holder_ids
            rec.holder_count = len(holders)
            rec.licensed_count = len(holders.filtered(lambda h: h.state == 'active'))
            rec.total_expected = rec.holder_count * (rec.fee_amount or 0.0)
            paid_sum = 0.0
            for h in holders:
                if h.charge_id:
                    paid_sum += h.charge_id.amount_paid or 0.0
                elif h.state == 'active':
                    paid_sum += rec.fee_amount or 0.0
            rec.total_collected = paid_sum

    def action_open(self):
        for rec in self:
            rec._compute_dates()
            rec.state = 'open'

    def action_generate_charges(self):
        for session in self:
            session._compute_dates()
            if session.fee_amount <= 0:
                raise UserError(_('Veuillez définir un montant de licence supérieur à zéro avant de générer les appels.'))
            for holder in session.holder_ids:
                if not holder.charge_id:
                    charge = self.env['judo.charge'].create({
                        'name': _('Licence sportive %s - %s') % (session.session_year, session.name),
                        'member_id': holder.member_id.id,
                        'company_id': session.company_id.id,
                        'charge_type': 'license',
                        'period_year': session.session_year,
                        'due_date': session.date_from or date(session.session_year, 1, 10),
                        'period': f"Année {session.session_year} (01/01/{session.session_year} - 31/12/{session.session_year})",
                        'amount_due': session.fee_amount,
                    })
                    holder.charge_id = charge
        return True

    def action_activate_paid_licenses(self):
        for session in self:
            session.action_generate_charges()
            activated = 0
            for holder in session.holder_ids:
                if holder.payment_ok and holder.state != 'active':
                    holder.state = 'active'
                    if not holder.license_number:
                        holder.license_number = f"LIC-{session.session_year}-{holder.member_id.id:04d}-{holder.id}"
                    activated += 1
            if not activated and not session.holder_ids:
                raise UserError(_('Ajoutez d’abord des adhérents à la session de licence.'))
            if session.state == 'draft':
                session.state = 'open'
        return True

    def action_close(self):
        for session in self:
            unpaid = session.holder_ids.filtered(lambda h: not h.payment_ok)
            if unpaid:
                names = ', '.join(unpaid.mapped('member_id.name'))
                raise UserError(_(
                    'Les adhérents suivants n’ont pas encore réglé leur licence : %s. Encaissez leurs paiements ou retirez-les avant de clôturer.'
                ) % names)
            for holder in session.holder_ids:
                holder.state = 'active'
                if not holder.license_number:
                    holder.license_number = f"LIC-{session.session_year}-{holder.member_id.id:04d}-{holder.id}"
            session.state = 'done'

    def action_archive(self):
        self.write({'state': 'archived'})


class JudoLicenseHolder(models.Model):
    _name = 'judo.license.holder'
    _description = 'Adhérent inscrit à une session de licence'
    _order = 'member_id'

    session_id = fields.Many2one('judo.license.session', string='Session / Olympiade', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='session_id.company_id', store=True, readonly=True)
    session_year = fields.Integer(related='session_id.session_year', store=True, readonly=True)
    date_from = fields.Date(related='session_id.date_from', store=True, readonly=True)
    date_to = fields.Date(related='session_id.date_to', store=True, readonly=True)
    member_id = fields.Many2one('judo.member', string='Adhérent', required=True)
    category_id = fields.Many2one(related='member_id.category_id', string='Catégorie', store=True)
    current_grade = fields.Selection(related='member_id.current_grade', string='Grade')
    charge_id = fields.Many2one('judo.charge', string='Appel de licence')
    amount_due = fields.Monetary(string='Montant licence', related='charge_id.amount_due', currency_field='currency_id')
    amount_paid = fields.Monetary(string='Déjà payé', related='charge_id.amount_paid', currency_field='currency_id')
    balance = fields.Monetary(string='Reste à payer', related='charge_id.balance', currency_field='currency_id')
    payment_ok = fields.Boolean(string='Payée', compute='_compute_payment_ok', store=True)
    license_number = fields.Char(string='N° Licence')
    # OBSOLÈTE (licence de club, plus de numéro fédéral) : champ conservé le temps que les anciennes vues
    # enregistrées en base soient remplacées par la mise à niveau. Peut être supprimé dans une version suivante.
    federation_number = fields.Char(string='N° licence fédérale (obsolète)')
    state = fields.Selection([
        ('pending', 'En attente de paiement'),
        ('active', 'Licencié (Valide)'),
        ('expired', 'Expirée')
    ], string='Statut licence', default='pending', tracking=True)
    currency_id = fields.Many2one(related='session_id.currency_id', readonly=True)

    _sql_constraints = [
        ('unique_member_license_session', 'unique(session_id, member_id)', 'Cet adhérent est déjà ajouté à cette session de licence.')
    ]

    @api.depends('charge_id.state', 'charge_id.balance', 'state')
    def _compute_payment_ok(self):
        for rec in self:
            if rec.charge_id:
                rec.payment_ok = rec.charge_id.state == 'paid' or (rec.charge_id.balance or 0.0) <= 0.005
            else:
                rec.payment_ok = rec.state == 'active'

    def _get_card_data(self):
        """Données imprimées sur la carte de licence (recto/verso)."""
        self.ensure_one()
        member = self.member_id
        company = self.company_id
        number = self.license_number or ''
        expiry = self.date_to.strftime('%d.%m.%Y') if self.date_to else ''
        birth = member.birth_date.strftime('%d.%m.%Y') if member.birth_date else ''
        gender = {'male': 'M', 'female': 'F'}.get(member.gender, '')
        qr_value = f"{company.name}|{number}|{member.name}|{expiry}"
        title = (company.judo_card_title or company.name or '').strip().upper()
        words = title.split()
        grade = dict(member._fields['current_grade'].selection).get(member.current_grade, '')
        values = {
            'last_name': (member.last_name or '').upper(),
            'first_name': (member.first_name or '').upper(),
            'category': member.category_id.name or '',
            'grade': grade,
            'join_date': member.join_date.strftime('%d/%m/%Y') if member.join_date else '',
            'expiry_fr': self.date_to.strftime('%d/%m/%Y') if self.date_to else '',
        }
        photo = member.photo
        return {
            # Recto (modèle « carte d'adhérent ») : images intégrées pour ne dépendre d'aucune URL
            'bg_recto': _static_data_uri('card_recto.jpg'),
            'bg_verso': _static_data_uri('card_verso.jpg'),
            'qr_src': self._barcode_data_uri('QR', qr_value, 300, 300) or
                      '/report/barcode/?barcode_type=QR&value=%s&width=300&height=300' % urllib.parse.quote(qr_value),
            'bar_src': self._barcode_data_uri('Code128', number or '-', 600, 120) or
                       '/report/barcode/?barcode_type=Code128&value=%s&width=600&height=120' % urllib.parse.quote(number or '-'),
            'photo_src': image_data_uri(photo) if photo else '',
            'title_white': ' '.join(words[:-1]) if len(words) > 1 else title,
            'title_yellow': words[-1] if len(words) > 1 else '',
            'title_pt': _fit_pt(title, 61.0, 15.0, 0.72),
            'verso_title_pt': _fit_pt(title, 56.0, 11.0, 0.72),
            'subtitle': (company.judo_card_subtitle or company.city or '').upper(),
            'subtitle_pt': _fit_pt((company.judo_card_subtitle or company.city or '').upper(), 54.0, 9.0, 0.70),
            'motto': company.judo_card_motto or 'Discipline – Respect – Excellence',
            'tagline': company.judo_card_tagline or "Plus qu'un club, une famille !",
            'footer_title': title,
            'footer_pt': _fit_pt(title, 36.0, 8.5, 0.70),
            'values': values,
            'value_pt': {k: _fit_pt(v, 20.0, 7.6, 0.68) for k, v in values.items()},
        } | {
            'number': number,
            'expiry': expiry,
            'birth': birth,
            'gender': gender,
            'grade': dict(member._fields['current_grade'].selection).get(member.current_grade, ''),
            'status': member.athlete_status or '',
            'name_upper': (member.name or '').upper(),
            'last_name': (member.last_name or '').upper(),
            'first_name': (member.first_name or '').upper(),
            'category': member.category_id.name or '',
            'join_date': member.join_date.strftime('%d/%m/%Y') if member.join_date else '',
            'expiry_fr': self.date_to.strftime('%d/%m/%Y') if self.date_to else '',
            'bar_url': '/report/barcode/?barcode_type=Code128&value=%s&width=600&height=100' % urllib.parse.quote(number or '-'),
            'name_chain': ' > '.join((member.name or '').split()),
            'qr_url': '/report/barcode/?barcode_type=QR&value=%s&width=200&height=200' % urllib.parse.quote(qr_value),
        }

    def _barcode_data_uri(self, barcode_type, value, width, height):
        """QR / code-barres généré côté serveur et intégré à la carte (vide si la génération échoue)."""
        try:
            png = self.env['ir.actions.report'].barcode(
                barcode_type, value, width=width, height=height, humanreadable=0, quiet=0)
            return 'data:image/png;base64,%s' % base64.b64encode(png).decode()
        except Exception:  # noqa: BLE001 - repli sur l'URL /report/barcode
            _logger.warning('Code-barres %s non généré pour %s', barcode_type, value, exc_info=True)
            return ''

    def action_print_license_card(self):
        self.ensure_one()
        if not (self.state == 'active' or self.payment_ok):
            raise UserError(_("La licence de %s n'est pas payée : la carte ne peut être éditée qu'après paiement.") % self.member_id.name)
        if self.state != 'active':
            self.state = 'active'
        if not self.license_number:
            self.license_number = f"LIC-{self.session_year}-{self.member_id.id:04d}-{self.id}"
        return self.env.ref('young_judo_management.action_report_license_card').report_action(self)

    def action_pay_license(self):
        self.ensure_one()
        session = self.session_id
        if session.fee_amount <= 0:
            raise UserError(_('Définissez d’abord le montant de la licence sur la session.'))
        if not self.charge_id:
            session.action_generate_charges()
        due_amt = self.charge_id.balance if (self.charge_id and self.charge_id.balance > 0) else session.fee_amount
        return {
            'type': 'ir.actions.act_window',
            'name': _('Paiement de licence - %s') % self.member_id.name,
            'res_model': 'judo.payment',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_company_id': session.company_id.id,
                'default_member_id': self.member_id.id,
                'default_payment_reason': 'license',
                'default_period_year': session.session_year,
                'default_charge_id': self.charge_id.id if self.charge_id else False,
                'default_amount': due_amt,
            }
        }


class JudoPromoterDashboard(models.Model):
    _name = 'judo.promoter.dashboard'
    _description = 'Tableau de bord global du promoteur'
    _order = 'id desc'

    name = fields.Char(string='Titre du tableau de bord', required=True, default=lambda self: _('Vue Promoteur - Synthèse %s') % fields.Date.today().year)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    year = fields.Integer(string='Année d’analyse', required=True, default=lambda self: fields.Date.today().year)
    month = fields.Selection(
        MONTH_SELECTION, string='Mois',
        help="Vide : toute l'année. Renseigné : les recettes et dépenses sont limitées à ce mois "
             "(effectif, licenciés, relances et reste à encaisser restent à la date du jour).")
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    total_members = fields.Integer(string='Adhérents actifs', compute='_compute_kpis')
    licensed_members_count = fields.Integer(string='Adhérents licenciés', compute='_compute_kpis')
    unlicensed_members_count = fields.Integer(string='Adhérents non licenciés', compute='_compute_kpis')
    license_rate_pct = fields.Float(string='Taux de licence (%)', compute='_compute_kpis')
    members_to_remind_count = fields.Integer(string='Adhérents à relancer', compute='_compute_kpis')

    total_income_year = fields.Monetary(string='Recettes encaissées (Année)', compute='_compute_kpis', currency_field='currency_id')
    license_income_year = fields.Monetary(string='Recettes licences (Année)', compute='_compute_kpis', currency_field='currency_id')
    monthly_income_year = fields.Monetary(string='Cotisations mensuelles (Année)', compute='_compute_kpis', currency_field='currency_id')
    grading_income_year = fields.Monetary(string='Passages de grades (Année)', compute='_compute_kpis', currency_field='currency_id')
    total_expenses_year = fields.Monetary(string='Dépenses payées (Année)', compute='_compute_kpis', currency_field='currency_id')
    total_salaries_year = fields.Monetary(string='Salaires payés (Année)', compute='_compute_kpis', currency_field='currency_id')
    net_result_year = fields.Monetary(string='Résultat net de l’année', compute='_compute_kpis', currency_field='currency_id')
    total_unpaid_balance = fields.Monetary(string='Reste à encaisser (Impayés)', compute='_compute_kpis', currency_field='currency_id')

    license_sessions_count = fields.Integer(string='Sessions / Olympiades licences', compute='_compute_kpis')
    grading_sessions_count = fields.Integer(string='Sessions passages de grades', compute='_compute_kpis')
    room_bookings_count = fields.Integer(string='Locations de salles', compute='_compute_kpis')
    overview_html = fields.Html(string='Synthèse visuelle de l’activité', compute='_compute_kpis')

    @api.depends('company_id', 'year', 'month')
    def _compute_kpis(self):
        Member = self.env['judo.member']
        Payment = self.env['judo.payment']
        Charge = self.env['judo.charge']
        Operation = self.env['judo.financial.operation']
        LicenseSession = self.env['judo.license.session']
        GradingSession = self.env['judo.grading.session']
        RoomBooking = self.env['judo.room.booking']

        for rec in self:
            yr = rec.year or fields.Date.today().year
            if rec.month:
                m = int(rec.month)
                start_dt = date(yr, m, 1)
                end_dt = date(yr, m, calendar.monthrange(yr, m)[1])
                plabel = f"{dict(MONTHS_FR)[m]} {yr}"
            else:
                start_dt = date(yr, 1, 1)
                end_dt = date(yr, 12, 31)
                plabel = str(yr)
            comp_domain = [('company_id', '=', rec.company_id.id)] if rec.company_id else []

            members = Member.search(comp_domain + [('active', '=', True)])
            licensed_members = members.filtered(lambda m: m.is_licensed_current_year)
            unlicensed_count = max(0, len(members) - len(licensed_members))
            rate = (len(licensed_members) * 100.0 / len(members)) if members else 0.0
            to_remind = len(members.filtered(lambda m: m.is_to_remind))

            payments = Payment.search(comp_domain + [
                ('state', '=', 'confirmed'),
                ('date', '>=', start_dt),
                ('date', '<=', end_dt),
            ])
            total_inc = sum(payments.mapped('amount'))
            lic_inc = sum(payments.filtered(lambda p: p.payment_reason == 'license').mapped('amount'))
            mon_inc = sum(payments.filtered(lambda p: p.payment_reason == 'monthly').mapped('amount'))
            grd_inc = sum(payments.filtered(lambda p: p.payment_reason == 'grading').mapped('amount'))

            ops = Operation.search(comp_domain + [
                ('state', '=', 'paid'),
                ('date', '>=', start_dt),
                ('date', '<=', end_dt),
            ])
            exp_amt = sum(ops.filtered(lambda o: o.operation_type == 'expense').mapped('amount'))
            sal_amt = sum(ops.filtered(lambda o: o.operation_type == 'salary').mapped('amount'))
            net_res = total_inc - exp_amt - sal_amt

            charges = Charge.search(comp_domain + [('balance', '>', 0)])
            # Un mois de cotisation ni payé ni consommé (aucune présence) n'est pas un impayé.
            consumed_cache = {}

            def _is_due(c):
                if c.charge_type != 'monthly' or c.amount_paid > 0 or not c.period_year or not c.period_month:
                    return True
                if c.member_id.id not in consumed_cache:
                    consumed_cache[c.member_id.id] = c.member_id._consumed_months()
                return (c.period_year, int(c.period_month)) in consumed_cache[c.member_id.id]
            unpaid_bal = sum(charges.filtered(_is_due).mapped('balance'))

            lic_sessions = LicenseSession.search(comp_domain + [('session_year', '=', yr)])
            grd_sessions = GradingSession.search(comp_domain)
            rooms = RoomBooking.search(comp_domain)

            rec.total_members = len(members)
            rec.licensed_members_count = len(licensed_members)
            rec.unlicensed_members_count = unlicensed_count
            rec.license_rate_pct = round(rate, 1)
            rec.members_to_remind_count = to_remind

            rec.total_income_year = total_inc
            rec.license_income_year = lic_inc
            rec.monthly_income_year = mon_inc
            rec.grading_income_year = grd_inc
            rec.total_expenses_year = exp_amt
            rec.total_salaries_year = sal_amt
            rec.net_result_year = net_res
            rec.total_unpaid_balance = unpaid_bal

            rec.license_sessions_count = len(lic_sessions)
            rec.grading_sessions_count = len(grd_sessions)
            rec.room_bookings_count = len(rooms)

            sym = rec.currency_id.symbol or 'FCFA'
            def f_amt(v):
                return f"{int(round(v or 0)):,}".replace(',', '.') + f" {sym}"

            net_color = '#198754' if net_res >= 0 else '#dc3545'
            rec.overview_html = (
                f'<div style="font-family: \'Segoe UI\', Arial, sans-serif; margin-top: 8px;">'
                f'  <div style="display: flex; flex-wrap: wrap; gap: 14px; margin-bottom: 18px;">'
                f'    <div style="flex: 1; min-width: 190px; background: linear-gradient(135deg, #1e3a8a, #2563eb); color: #fff; border-radius: 12px; padding: 16px; box-shadow: 0 3px 10px rgba(37,99,235,0.2);">'
                f'      <div style="font-size: 12px; text-transform: uppercase; opacity: 0.9;">Effectif Actif</div>'
                f'      <div style="font-size: 28px; font-weight: 800; margin: 6px 0;">{len(members)}</div>'
                f'      <div style="font-size: 12px;">&#192; relancer : <strong>{to_remind}</strong></div>'
                f'    </div>'
                f'    <div style="flex: 1; min-width: 190px; background: linear-gradient(135deg, #065f46, #10b981); color: #fff; border-radius: 12px; padding: 16px; box-shadow: 0 3px 10px rgba(16,185,129,0.2);">'
                f'      <div style="font-size: 12px; text-transform: uppercase; opacity: 0.9;">Licenci&#233;s ({plabel})</div>'
                f'      <div style="font-size: 28px; font-weight: 800; margin: 6px 0;">{len(licensed_members)} <span style="font-size: 15px;">({rec.license_rate_pct}%)</span></div>'
                f'      <div style="font-size: 12px;">Non licenci&#233;s : <strong>{unlicensed_count}</strong></div>'
                f'    </div>'
                f'    <div style="flex: 1; min-width: 190px; background: linear-gradient(135deg, #0f766e, #14b8a6); color: #fff; border-radius: 12px; padding: 16px; box-shadow: 0 3px 10px rgba(20,184,166,0.2);">'
                f'      <div style="font-size: 12px; text-transform: uppercase; opacity: 0.9;">Recettes Encaiss&#233;es ({plabel})</div>'
                f'      <div style="font-size: 22px; font-weight: 800; margin: 6px 0;">{f_amt(total_inc)}</div>'
                f'      <div style="font-size: 12px;">Licences : <strong>{f_amt(lic_inc)}</strong></div>'
                f'    </div>'
                f'    <div style="flex: 1; min-width: 190px; background: #ffffff; border: 2px solid {net_color}; border-radius: 12px; padding: 16px; box-shadow: 0 2px 8px rgba(0,0,0,0.05);">'
                f'      <div style="font-size: 12px; text-transform: uppercase; color: #475569; font-weight: 700;">R&#233;sultat Net ({plabel})</div>'
                f'      <div style="font-size: 22px; font-weight: 800; color: {net_color}; margin: 6px 0;">{f_amt(net_res)}</div>'
                f'      <div style="font-size: 12px; color: #64748b;">Reste &#224; encaisser : <strong>{f_amt(unpaid_bal)}</strong></div>'
                f'    </div>'
                f'  </div>'
                f'  <div style="display: flex; flex-wrap: wrap; gap: 14px;">'
                f'    <div style="flex: 1; min-width: 280px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px;">'
                f'      <div style="font-size: 14px; font-weight: 700; color: #0f172a; margin-bottom: 10px; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px;">R&#233;partition des Recettes ({plabel})</div>'
                f'      <table style="width: 100%; border-collapse: collapse; font-size: 13px;">'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Licences sportives (01/01 - 31/12)</td><td style="text-align: right; font-weight: 700;">{f_amt(lic_inc)}</td></tr>'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Cotisations mensuelles</td><td style="text-align: right; font-weight: 700;">{f_amt(mon_inc)}</td></tr>'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Passages de grades</td><td style="text-align: right; font-weight: 700;">{f_amt(grd_inc)}</td></tr>'
                f'        <tr style="border-top: 1px solid #cbd5e1;"><td style="padding: 6px 0; font-weight: 700;">Total Encaissements</td><td style="text-align: right; font-weight: 800; color: #0f766e;">{f_amt(total_inc)}</td></tr>'
                f'      </table>'
                f'    </div>'
                f'    <div style="flex: 1; min-width: 280px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px;">'
                f'      <div style="font-size: 14px; font-weight: 700; color: #0f172a; margin-bottom: 10px; border-bottom: 1px solid #e2e8f0; padding-bottom: 6px;">Charges &amp; Activit&#233;s du Complexe ({plabel})</div>'
                f'      <table style="width: 100%; border-collapse: collapse; font-size: 13px;">'
                f'        <tr><td style="padding: 5px 0; color: #334155;">D&#233;penses pay&#233;es</td><td style="text-align: right; font-weight: 700; color: #b91c1c;">{f_amt(exp_amt)}</td></tr>'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Salaires pay&#233;s</td><td style="text-align: right; font-weight: 700; color: #b91c1c;">{f_amt(sal_amt)}</td></tr>'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Sessions licences / grades</td><td style="text-align: right; font-weight: 700;">{len(lic_sessions)} / {len(grd_sessions)}</td></tr>'
                f'        <tr><td style="padding: 5px 0; color: #334155;">Locations de salles</td><td style="text-align: right; font-weight: 700;">{len(rooms)}</td></tr>'
                f'      </table>'
                f'    </div>'
                f'  </div>'
                f'</div>'
            )

    def action_open_members(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Adhérents'),
            'res_model': 'judo.member',
            'view_mode': 'kanban,tree,form',
            'domain': [('company_id', '=', self.company_id.id)],
        }

    def action_open_license_sessions(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Sessions & Olympiades de Licences'),
            'res_model': 'judo.license.session',
            'view_mode': 'tree,form',
            'domain': [('company_id', '=', self.company_id.id)],
        }

    def action_open_payments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Paiements & Tickets'),
            'res_model': 'judo.payment',
            'view_mode': 'tree,form',
            'domain': [('company_id', '=', self.company_id.id)],
        }

    def action_open_financial_operations(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Dépenses & Salaires'),
            'res_model': 'judo.financial.operation',
            'view_mode': 'tree,form',
            'domain': [('company_id', '=', self.company_id.id)],
        }
