/** @odoo-module **/
import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

/**
 * Grille Janvier - Décembre de la fiche adhérent.
 * Un clic sur un mois le marque (ou le démarque) « non consommé » : il n'est alors plus dû.
 * Les mois payés (en tout ou partie) ou hors cotisation ne sont pas cliquables.
 */
export class JudoMonthGrid extends Component {
    static template = "young_judo_management.JudoMonthGrid";
    static props = { ...standardFieldProps };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
    }

    get data() {
        return this.props.record.data[this.props.name] || { year: 0, months: [] };
    }

    get legend() {
        return [
            { color: "#155724", label: "Payé" },
            { color: "#856404", label: "Paiement partiel" },
            { color: "#984c0c", label: "En cours (avant le 10)" },
            { color: "#721c24", label: "Impayé / En retard" },
            { color: "#6c757d", label: "Non consommé (rien dû)" },
            { color: "#495057", label: "À venir" },
            { color: "#adb5bd", label: "Non inscrit" },
        ];
    }

    async onClickMonth(mo) {
        if (!mo.clickable || this.busy) {
            return;
        }
        this.busy = true;
        try {
            const record = this.props.record;
            // Enregistre d'abord les modifications en cours sur la fiche, pour ne pas les perdre au rechargement.
            await record.save();
            const nowSkipped = await this.orm.call("judo.member", "action_toggle_month_skip", [
                [record.resId],
                this.data.year,
                mo.month,
            ]);
            await record.load();
            if (record.model && record.model.notify) {
                record.model.notify();
            }
            this.notification.add(
                nowSkipped
                    ? `${mo.label} ${this.data.year} : marqué non consommé (rien dû).`
                    : `${mo.label} ${this.data.year} : de nouveau pris en compte.`,
                { type: "success" }
            );
        } finally {
            this.busy = false;
        }
    }
}

registry.category("fields").add("judo_month_grid", {
    component: JudoMonthGrid,
    supportedTypes: ["json"],
});
