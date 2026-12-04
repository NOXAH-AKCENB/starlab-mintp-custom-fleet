from odoo import api, models
from datetime import date
import calendar

class FinancialSummaryReport(models.AbstractModel):
    _name = 'report.young_judo_management.report_financial_summary'
    _description = 'État financier périodique du club'

    @api.model
    def _get_report_values(self, docids, data=None):
        wizard = self.env['judo.financial.report.wizard'].browse(docids)
        w = wizard[:1]
        if w.period_type == 'month':
            month = int(w.month)
            start = date(w.year, month, 1)
            end = date(w.year, month, calendar.monthrange(w.year, month)[1])
            label = '%02d/%s' % (month, w.year)
        else:
            start, end = date(w.year, 1, 1), date(w.year, 12, 31)
            label = str(w.year)
        company = w.company_id
        payments = self.env['judo.payment'].search([('company_id', '=', company.id), ('state', '=', 'confirmed'), ('date', '>=', start), ('date', '<=', end)])
        operations = self.env['judo.financial.operation'].search([('company_id', '=', company.id), ('state', '=', 'paid'), ('date', '>=', start), ('date', '<=', end)])
        income = sum(payments.mapped('amount'))
        expenses = sum(operations.filtered(lambda x: x.operation_type == 'expense').mapped('amount'))
        salaries = sum(operations.filtered(lambda x: x.operation_type == 'salary').mapped('amount'))
        return {'doc_ids': docids, 'doc_model': 'judo.financial.report.wizard', 'docs': wizard, 'period_label': label, 'total_income': income, 'total_expenses': expenses, 'total_salaries': salaries, 'net_result': income-expenses-salaries, 'operations': operations}
