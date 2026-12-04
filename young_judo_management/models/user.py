from odoo import fields, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    judo_category_ids = fields.Many2many(
        'judo.category', 'judo_user_category_rel', 'user_id', 'category_id',
        string='Catégories gérées (Judo)',
        help="Si renseigné, l'utilisateur ne voit que les adhérents (et leurs appels, paiements, licences) "
             "de ces catégories. Laisser vide pour un accès à toutes les catégories.")
