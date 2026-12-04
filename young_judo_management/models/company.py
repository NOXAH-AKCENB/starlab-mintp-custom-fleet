import secrets

from odoo import api, fields, models

RULES_FR = (
    "L'utilisation de cette carte est régie par le règlement intérieur du club. "
    "Elle est à usage individuel et donne accès aux activités organisées par le club "
    "durant sa période de validité."
)
RULES_EN = (
    "The use of this card is governed by the internal regulations of the club. "
    "It is for individual use and gives access to the activities organized by the club "
    "during its period of validity."
)

# Anciens textes par défaut (version « fédération ») : remplacés automatiquement s'ils n'ont pas été personnalisés.
OLD_RULES_FR = (
    "L'utilisation de cette carte est régie par les textes et le règlement intérieur de la fédération. "
    "Elle est à usage individuel et donne accès à toutes les activités organisées par la fédération "
    "durant sa période de validité."
)
OLD_RULES_EN = (
    "The use of this card is governed by the texts and internal regulations of the federation. "
    "It is for individual use and gives access to all the activities organized by the federation "
    "during its period of validity."
)


class ResCompany(models.Model):
    _inherit = 'res.company'

    # Carte de LICENCE DE CLUB : l'émetteur est la société (nom, logo) ; pas de fédération.
    # OBSOLÈTES (licence de club) : conservés le temps que les anciennes vues soient remplacées ; à supprimer ensuite.
    judo_federation_name = fields.Char(string='Fédération (obsolète)')
    judo_federation_name_en = fields.Char(string='Fédération EN (obsolète)')
    judo_federation_logo = fields.Image(string='Logo fédération (obsolète)', max_width=256, max_height=256)
    # Le signataire des cartes est le manager du club (les noms techniques « president » sont conservés).
    judo_president_title = fields.Char(string='Fonction du manager', default='Manager')
    judo_president_name = fields.Char(string='Nom du manager')
    judo_president_signature = fields.Image(string='Signature du manager', max_width=512, max_height=256)
    judo_session_price = fields.Float(
        string='Prix d’une séance hors cotisation',
        help="Montant de l'impayé généré quand un adhérent est pointé sans cotisation valide "
             "(périodique échue ou séances épuisées). 0 : pas d'impayé automatique, la présence est seulement signalée.")
    judo_checkin_key = fields.Char(
        string='Clé du pointage biométrique', groups='base.group_system', copy=False,
        help="Clé secrète que le terminal biométrique envoie dans l'en-tête X-Judo-Key.")
    # Textes du recto de la carte (vides = valeurs par défaut indiquées dans l'aide).
    judo_card_title = fields.Char(string='Titre de la carte',
                                  help="Grand titre du bandeau, dernier mot en jaune. Vide = nom de la société.")
    judo_card_subtitle = fields.Char(string='Sous-titre de la carte', help="Ex. : PMA JUDO CLUB SOA. Vide = ville de la société.")
    judo_card_motto = fields.Char(string='Devise', help="Vide = « Discipline – Respect – Excellence ».")
    judo_card_tagline = fields.Char(string='Slogan du bas', help="Vide = « Plus qu'un club, une famille ! ».")
    judo_license_rules_fr = fields.Text(string='Texte du verso (FR)', default=RULES_FR)
    judo_license_rules_en = fields.Text(string='Texte du verso (EN)', default=RULES_EN)

    def action_generate_checkin_key(self):
        self.ensure_one()
        self.sudo().judo_checkin_key = secrets.token_urlsafe(32)
        return True

    @api.model
    def _judo_migrate_card_texts(self):
        """Appelée à chaque mise à niveau : remplace les anciens textes « fédération » restés par défaut."""
        for company in self.sudo().search([]):
            vals = {}
            if (company.judo_president_title or '') in ('', 'Président / President'):
                vals['judo_president_title'] = 'Manager'
            if (company.judo_license_rules_fr or '') in ('', OLD_RULES_FR):
                vals['judo_license_rules_fr'] = RULES_FR
            if (company.judo_license_rules_en or '') in ('', OLD_RULES_EN):
                vals['judo_license_rules_en'] = RULES_EN
            if vals:
                company.write(vals)
        return True
