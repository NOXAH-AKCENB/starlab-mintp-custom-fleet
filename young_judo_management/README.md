# Gestion de club de judo et de complexe — Odoo 17

## Installation / mise à jour
1. Copier le dossier `young_judo_management` dans un chemin déclaré dans `addons_path`.
2. Redémarrer Odoo.
3. Mettre à jour la liste des applications.
4. Mettre à niveau le module existant depuis Applications (ou `-u young_judo_management`).
5. Ajouter les utilisateurs au groupe « Gestion du club - Utilisateur » ou « Gestion du club - Responsable ».

## Fonctions ajoutées dans cette version
- Interface et libellés en français.
- Fiche individuelle d'adhérent imprimable.
- Reçu de caisse PDF au format ticket thermique (largeur de page 75 mm) pour chaque paiement confirmé.
- Enregistrement des dépenses et salaires effectivement payés.
- État financier mensuel ou annuel : encaissements, dépenses, salaires et solde de gestion.
- Cloisonnement multi-sociétés : chaque adhérent, famille, paiement, appel, session de grade, réservation et opération financière est rattaché à une société.

## Nouveautés 7.1
- **Mois « non consommé » cliquable** : sur la fiche adhérent, onglet « Situation annuelle », un clic sur un mois le marque (ou le démarque) comme non consommé. Il n'est alors plus dû (relances, paiement famille, montant à régler). Un mois déjà payé ne peut pas être modifié.
- **Payer plusieurs mois (adhérent)** : bouton sur la fiche adhérent et menu Finances. Choix de plusieurs mois, un paiement et un reçu par mois, répartis du plus ancien au plus récent.
- **Carte d'adhérent** : bloc signature légèrement abaissé.

À la mise à niveau, vider le cache des assets (mode développeur : Paramètres > Technique, ou recharger la page avec Ctrl+Maj+R) pour charger le nouveau widget de la grille.

## Multi-sociétés
Activer le mode multi-sociétés dans les paramètres Odoo, créer une société par club, puis autoriser les utilisateurs aux sociétés concernées dans leur fiche utilisateur. L'utilisateur sélectionne le club actif dans le sélecteur de sociétés Odoo. Les enregistrements sont filtrés par sociétés autorisées.

## Important — comptabilité
Les états financiers du module sont des états de gestion calculés à partir des paiements confirmés et des dépenses/salaires marqués comme payés. Ils ne remplacent pas les écritures et états légaux de la comptabilité générale Odoo. Pour une comptabilité certifiée, configurer les journaux, comptes, factures et écritures dans l'application Comptabilité. Le reçu fourni est un justificatif de paiement de caisse, pas une facture fiscale numérotée par la comptabilité.

## Mise à niveau
Sauvegarder la base et le filestore avant toute mise à niveau. La mise à niveau conserve les données existantes, mais doit être testée sur une copie de la base avant production.
