from odoo import fields, models

from .finance import MONTH_SELECTION


class JudoMemberMonthSkip(models.Model):
    """Mois déclaré « non consommé » à la main sur la fiche adhérent.

    Un mois non consommé n'est pas dû : il n'entre ni dans les relances, ni dans le montant à régler
    (même si l'adhérent a eu des présences ce mois-là). Un mois déjà payé ne peut pas être déclaré
    non consommé.
    """
    _name = 'judo.member.month.skip'
    _description = 'Mois non consommé (saisi manuellement)'
    _order = 'year desc, month'

    member_id = fields.Many2one('judo.member', string='Adhérent', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='member_id.company_id', store=True, readonly=True)
    year = fields.Integer(string='Année', required=True)
    month = fields.Selection(MONTH_SELECTION, string='Mois', required=True)

    _sql_constraints = [
        ('unique_member_month', 'unique(member_id, year, month)', 'Ce mois est déjà marqué non consommé.'),
    ]
