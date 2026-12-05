-- Ajoute les colonnes res_company du module young_judo_management (v7+) qui manquent dans la base.
-- Idempotent : peut être relancé sans risque (ADD COLUMN IF NOT EXISTS, valeurs par défaut seulement si NULL).
-- Corrige : "column res_company.judo_card_title does not exist" (page de connexion en erreur 500).
--
-- Usage :  psql -d nova-bd-prod2026 -f add_company_columns.sql
-- Faire une sauvegarde avant. Ensuite, mettre quand même le module à niveau (-u young_judo_management)
-- pour mettre à jour les vues, les droits et les autres tables.

BEGIN;

ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_federation_name    varchar;   -- obsolète, conservé
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_federation_name_en varchar;   -- obsolète, conservé
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_president_title    varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_president_name     varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_session_price      numeric;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_checkin_key        varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_card_title         varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_card_subtitle      varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_card_motto         varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_card_tagline       varchar;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_license_rules_fr   text;
ALTER TABLE res_company ADD COLUMN IF NOT EXISTS judo_license_rules_en   text;
-- Les images (logo fédération, signature du manager) sont stockées comme pièces jointes : aucune colonne à créer.

-- Valeurs par défaut du module (uniquement là où la colonne est vide).
UPDATE res_company SET judo_president_title = 'Manager'
 WHERE judo_president_title IS NULL OR judo_president_title = '';
UPDATE res_company SET judo_session_price = 0
 WHERE judo_session_price IS NULL;
UPDATE res_company SET judo_license_rules_fr =
  $fr$L'utilisation de cette carte est régie par le règlement intérieur du club. Elle est à usage individuel et donne accès aux activités organisées par le club durant sa période de validité.$fr$
 WHERE judo_license_rules_fr IS NULL OR judo_license_rules_fr = '';
UPDATE res_company SET judo_license_rules_en =
  $en$The use of this card is governed by the internal regulations of the club. It is for individual use and gives access to the activities organized by the club during its period of validity.$en$
 WHERE judo_license_rules_en IS NULL OR judo_license_rules_en = '';

COMMIT;

-- Vérification : doit lister les 12 colonnes.
SELECT column_name, data_type FROM information_schema.columns
 WHERE table_name = 'res_company' AND column_name LIKE 'judo\_%' ESCAPE '\'
 ORDER BY column_name;
