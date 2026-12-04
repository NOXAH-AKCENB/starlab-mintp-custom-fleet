{
    "name": "Gestion de club de judo et de complexe",
    "version": "17.0.7.1.0",
    "category": "Services / Sport",
    "summary": "Gestion multi-sociétés des clubs, adhérents, finances et activités",
    "description": "Solution de gestion pour club de judo et complexe multiservices.",
    "author": "Nova Company Technology",
    "license": "LGPL-3",
    "depends": ["base", "mail", "contacts", "product", "stock", "hr", "account"],
    "data": [
        "security/security.xml",
        "security/ir.model.access.csv",
        "data/sequences.xml",
        "data/categories.xml",
        "data/months.xml",
        "data/cron_reminders.xml",
        "data/card_migration.xml",
        "data/cron_subscriptions.xml",
        "views/multi_payment_views.xml",
        "views/member_views.xml",
        "views/finance_views.xml",
        "views/accounting_views.xml",
        "views/license_views.xml",
        "views/grading_views.xml",
        "views/operations_views.xml",
        "reports/report_templates.xml",
        "reports/report_actions.xml",
        "reports/additional_report_actions.xml",
        "reports/license_card.xml",
        "views/menus.xml",
        "views/family_payment_views.xml",
        "views/user_views.xml",
        "views/subscription_views.xml"
    ],
    "assets": {
        "web.assets_backend": [
            "young_judo_management/static/src/js/month_grid.js",
            "young_judo_management/static/src/xml/month_grid.xml",
            "young_judo_management/static/src/css/month_grid.css"
        ]
    },
    "application": True,
    "installable": True
}
