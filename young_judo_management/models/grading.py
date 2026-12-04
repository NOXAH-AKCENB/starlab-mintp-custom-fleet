from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from .member import GRADES

class JudoGradingSession(models.Model):
    _name = 'judo.grading.session'
    _description = 'Session de passage de grade'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'session_date desc, id desc'

    name = fields.Char(required=True, default=lambda self: _('Nouvelle session'), tracking=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company, tracking=True)
    session_date = fields.Date(required=True, default=fields.Date.context_today)
    location = fields.Char()
    examiner = fields.Char(string='Examinateur')
    fee_amount = fields.Monetary(string='Frais de passage par candidat', currency_field='currency_id', default=0.0)
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)
    state = fields.Selection([('draft','Préparation'),('open','Inscriptions ouvertes'),('done','Terminée'),('archived','Archivée')], default='draft', tracking=True)
    candidate_ids = fields.One2many('judo.grading.candidate', 'session_id', string='Candidats')
    notes = fields.Text()

    def action_open(self):
        self.write({'state':'open'})

    def action_generate_fees(self):
        for session in self:
            if session.fee_amount <= 0:
                raise UserError(_('Renseignez un montant de frais de passage supérieur à zéro.'))
            for candidate in session.candidate_ids.filtered(lambda c: not c.charge_id):
                charge = self.env['judo.charge'].create({
                    'name': _('Passage de grade - %s') % session.name,
                    'member_id': candidate.member_id.id,
                    'company_id': session.company_id.id,
                    'charge_type': 'grading',
                    'due_date': session.session_date,
                    'period': session.name,
                    'amount_due': session.fee_amount,
                })
                candidate.charge_id = charge
        return True

    def action_finish(self):
        for session in self:
            if any(not c.payment_ok for c in session.candidate_ids):
                raise UserError(_('Tous les candidats doivent avoir réglé les frais de passage avant la clôture.'))
            if any(c.result == 'pending' for c in session.candidate_ids):
                raise UserError(_('Veuillez renseigner le résultat de chaque candidat avant de terminer la session.'))
            for candidate in session.candidate_ids.filtered(lambda c: c.result == 'passed'):
                candidate.member_id.current_grade = candidate.requested_grade
            session.state = 'done'

    def action_archive(self):
        self.write({'state':'archived'})

    def action_print_evaluation(self):
        return self.env.ref('young_judo_management.action_report_grading_evaluation').report_action(self)

    def action_print_pv(self):
        return self.env.ref('young_judo_management.action_report_grading_pv').report_action(self)

class JudoGradingCandidate(models.Model):
    _name = 'judo.grading.candidate'
    _description = 'Candidat au passage de grade'
    _order = 'requested_grade, member_id'

    session_id = fields.Many2one('judo.grading.session', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='session_id.company_id', store=True, readonly=True)
    member_id = fields.Many2one('judo.member', required=True)
    category_id = fields.Many2one(related='member_id.category_id', store=True)
    current_grade = fields.Selection(related='member_id.current_grade')
    requested_grade = fields.Selection(GRADES, required=True)
    charge_id = fields.Many2one('judo.charge', string='Frais de passage')
    payment_ok = fields.Boolean(compute='_compute_payment_ok')
    result = fields.Selection([('pending','En attente'),('passed','Admis'),('failed','Non admis'),('absent','Absent')], default='pending', required=True)
    score = fields.Float(string='Note / 20')
    evaluation = fields.Text(string='Observations')

    _sql_constraints = [('unique_candidate_session', 'unique(session_id, member_id)', 'Cet adhérent est déjà inscrit à cette session.')]

    @api.depends('charge_id.state')
    def _compute_payment_ok(self):
        for rec in self:
            rec.payment_ok = bool(rec.charge_id and rec.charge_id.state == 'paid')

    @api.constrains('score')
    def _check_score(self):
        for rec in self:
            if rec.score < 0 or rec.score > 20:
                raise ValidationError(_('La note doit être comprise entre 0 et 20.'))
