from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class JudoRoomBooking(models.Model):
    _name = 'judo.room.booking'
    _description = 'Location de salle / infrastructure'
    _inherit = ['mail.thread']
    _order = 'start_datetime desc'

    name = fields.Char(required=True)
    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    customer_id = fields.Many2one('res.partner', string='Client / organisateur')
    activity = fields.Char(string='Activité')
    room = fields.Char(string='Salle')
    start_datetime = fields.Datetime(required=True)
    end_datetime = fields.Datetime(required=True)
    amount = fields.Monetary(currency_field='currency_id')
    state = fields.Selection([('draft','Brouillon'),('reserved','Réservée'),('done','Terminée'),('cancelled','Annulée')], default='draft', tracking=True)
    notes = fields.Text()
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    @api.constrains('start_datetime','end_datetime')
    def _check_dates(self):
        for rec in self:
            if rec.start_datetime and rec.end_datetime and rec.end_datetime <= rec.start_datetime:
                raise ValidationError(_('La fin doit être postérieure au début.'))

class JudoStaff(models.Model):
    _name = 'judo.staff'
    _description = 'Personnel du club'

    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    employee_id = fields.Many2one('hr.employee', required=True)
    role = fields.Selection([('coach','Entraîneur'),('admin','Administration'),('support','Support'),('other','Autre')], default='coach')
    start_date = fields.Date()
    active = fields.Boolean(default=True)
    notes = fields.Text()

class JudoProductLink(models.Model):
    _name = 'judo.product.link'
    _description = 'Référencement matériel du club'

    company_id = fields.Many2one('res.company', string='Club / société', required=True, default=lambda self: self.env.company)
    product_id = fields.Many2one('product.product', required=True, string='Article')
    category = fields.Selection([('kimono','Kimono'),('belt','Ceinture'),('equipment','Matériel'),('other','Autre')], default='kimono')
    sale_price = fields.Float(related='product_id.lst_price', readonly=False)
    notes = fields.Text()
