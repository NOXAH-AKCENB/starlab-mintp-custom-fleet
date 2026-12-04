import calendar
import functools
import json
import logging
import urllib.parse
from datetime import date

from markupsafe import Markup, escape

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from ..models.member import MONTHS_FR, _fmt_fcfa, wa_number

_logger = logging.getLogger(__name__)

CSS = """
*{box-sizing:border-box}body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f1f5f9;color:#0f172a}
header{background:#1e3a8a;color:#fff;padding:12px 14px;position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:10px}
header a{color:#fff;text-decoration:none}header h1{font-size:17px;margin:0;flex:1}
nav{display:flex;gap:6px;overflow-x:auto;padding:8px 10px;background:#fff;border-bottom:1px solid #e2e8f0;position:sticky;top:46px;z-index:4}
nav a{white-space:nowrap;padding:7px 12px;border-radius:16px;background:#e2e8f0;color:#0f172a;text-decoration:none;font-size:14px}
nav a.on{background:#1e3a8a;color:#fff}main{padding:10px;max-width:760px;margin:0 auto}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}
.card{background:#fff;border-radius:10px;padding:12px;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.card b{display:block;font-size:22px;margin-top:2px}.card small{color:#64748b}
.row{display:block;background:#fff;border-radius:10px;padding:10px 12px;margin-bottom:8px;color:inherit;text-decoration:none;box-shadow:0 1px 2px rgba(0,0,0,.06)}
.row .t{font-weight:600}.row .s{font-size:13px;color:#64748b;margin-top:2px}
.b{display:inline-block;font-size:11px;padding:2px 8px;border-radius:10px;margin-right:4px;font-weight:600}
.ok{background:#d1fae5;color:#065f46}.ko{background:#fee2e2;color:#991b1b}.nt{background:#e2e8f0;color:#475569}.wa{background:#fef3c7;color:#92400e}
form.s{display:flex;gap:6px;margin-bottom:10px}form.s input{flex:1;padding:10px;border:1px solid #cbd5e1;border-radius:8px;font-size:16px}
form.s button{padding:10px 14px;border:0;border-radius:8px;background:#1e3a8a;color:#fff}
.months{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}.months div{text-align:center;font-size:12px;padding:8px 2px;border-radius:8px}
.m-paid{background:#d1fae5}.m-partial{background:#fef3c7}.m-unpaid{background:#fee2e2}.m-due_soon{background:#ffedd5}.m-future,.m-na{background:#f1f5f9;color:#94a3b8}
h2{font-size:15px;margin:14px 2px 6px}.kv{display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid #f1f5f9;font-size:14px}
.btn{display:inline-block;padding:9px 14px;border-radius:8px;background:#16a34a;color:#fff;text-decoration:none;font-size:14px;margin:4px 4px 0 0}
button.btn{border:0;font-family:inherit;cursor:pointer}.btn.gr{background:#64748b}.btn.no{background:#dc2626}
"""

NAV = [('/judo/m', 'Accueil'), ('/judo/m/members', 'Adhérents'), ('/judo/m/families', 'Familles'),
       ('/judo/m/sessions', 'Séances'), ('/judo/m/payments', 'Paiements'), ('/judo/m/licenses', 'Licences'),
       ('/judo/m/operations', 'Dépenses & salaires')]


# Déconnexion puis retour sur la page de connexion de l'interface mobile (sans passer par le back-office).
LOGOUT_URL = '/web/session/logout?redirect=' + urllib.parse.quote('/web/login?redirect=/judo/m', safe='')


def _page(title, body, active='/judo/m'):
    nav = ''.join(
        f'<a href="{u}" class="{"on" if u == active else ""}">{escape(l)}</a>' for u, l in NAV)
    html = (
        '<!doctype html><html lang="fr"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        '<meta name="theme-color" content="#1e3a8a"/>'
        '<link rel="manifest" href="/judo/m/manifest.webmanifest"/>'
        f'<title>{escape(title)}</title><style>{CSS}</style></head><body>'
        f'<header><h1>{escape(title)}</h1>{_company_selector()}'
        f'<a href="{LOGOUT_URL}" style="font-size:13px;border:1px solid #fff;border-radius:6px;padding:5px 9px"'
        f' title="{escape(request.env.user.name or "")}">Déconnexion</a></header>'
        f'<nav>{nav}</nav><main>{body}</main></body></html>'
    )
    return request.make_response(html, headers=[('Content-Type', 'text/html; charset=utf-8')])


def _badge(text, cls):
    return f'<span class="b {cls}">{escape(text)}</span>'


def _login_redirect():
    target = urllib.parse.quote(request.httprequest.full_path.rstrip('?'), safe='')
    return request.redirect(f'/web/login?redirect={target}', 303)


def _mobile(func):
    """Redirige vers le login si personne n'est connecté (y compris quand aucune base n'est choisie)."""
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        if not request.db or not request.session.uid:
            return _login_redirect()
        request.update_env(user=request.session.uid)
        try:
            request.session.check_security()
        except http.SessionExpiredException:
            # Session invalidée : on la ferme pour éviter une boucle avec la page de connexion.
            target = urllib.parse.quote('/web/login?redirect=/judo/m', safe='')
            return request.redirect(f'/web/session/logout?redirect={target}', 303)
        except Exception:
            _logger.warning("judo mobile: check_security indisponible, session acceptée", exc_info=True)
        user = request.env.user
        if not user.exists():
            return _login_redirect()
        if not (user.has_group('young_judo_management.group_judo_user') or user.has_group('base.group_system')):
            body = ('<div class="card"><b style="font-size:17px">Accès refusé</b><p>Le compte '
                    f'<strong>{escape(user.login)}</strong> n\'a pas accès à la gestion du club.</p>'
                    '<p>Demandez à un administrateur de l\'ajouter au groupe « Gestion du club - Utilisateur » '
                    '(Réglages, Utilisateurs).</p><a class="btn" href="/web/session/logout?redirect=/judo/m">Changer de compte</a></div>')
            response = _page('Accès refusé', body)
            response.status_code = 403
            return response
        # Sociétés actives : choix mémorisé dans un cookie, limité aux sociétés autorisées de l'utilisateur.
        allowed = request.env.user.company_ids
        choice = request.httprequest.cookies.get('judo_cid', '')
        if choice == 'all' and len(allowed) > 1:
            ids = allowed.ids
        elif choice.isdigit() and int(choice) in allowed.ids:
            ids = [int(choice)]
        else:
            ids = [request.env.user.company_id.id]
        request.update_env(context=dict(request.session.context, allowed_company_ids=ids))
        return func(self, *args, **kwargs)
    return wrapper


def _company_selector():
    """Liste déroulante de société, affichée seulement si l'utilisateur en a plusieurs."""
    allowed = request.env.user.company_ids
    if len(allowed) < 2:
        return ''
    active = request.env.context.get('allowed_company_ids') or []
    current = 'all' if len(active) == len(allowed) else str(active[0] if active else '')
    opts = [('all', 'Toutes les sociétés')] + [(str(c.id), c.name) for c in allowed]
    options = ''.join(
        f'<option value="{escape(v)}"{" selected" if v == current else ""}>{escape(n)}</option>' for v, n in opts)
    return ('<select aria-label="Société" style="max-width:45%;padding:6px;border-radius:6px;border:0;font-size:14px" '
            "onchange=\"location.href='/judo/m/company/'+this.value+'?next='+encodeURIComponent(location.pathname+location.search)\">"
            f'{options}</select>')


class JudoMobile(http.Controller):
    """Interface mobile légère, en lecture seule. Respecte les droits et les sociétés de l'utilisateur."""

    def _check(self):
        user = request.env.user
        if not (user.has_group('young_judo_management.group_judo_user') or user.has_group('base.group_system')):
            raise request.not_found()

    def _member_row(self, m):
        lic = _badge('Licencié', 'ok') if m.is_licensed_current_year else _badge('Non licencié', 'nt')
        rem = _badge('À relancer', 'ko') if m.is_to_remind else _badge('À jour', 'ok')
        grade = dict(m._fields['current_grade'].selection).get(m.current_grade, '')
        extra = f' · Dû : {escape(_fmt_fcfa(m.total_reminder_due))}' if m.is_to_remind else ''
        return (f'<a class="row" href="/judo/m/member/{m.id}"><div class="t">{escape(m.name)}</div>'
                f'<div class="s">{escape(m.category_id.name or "")} · Ceinture {escape(grade)}{extra}</div>'
                f'<div style="margin-top:6px">{lic}{rem}</div></a>')

    @http.route('/judo/m/manifest.webmanifest', type='http', auth='none')
    def manifest(self, **kw):
        data = {
            'name': 'Club Judo', 'short_name': 'Club Judo', 'start_url': '/judo/m', 'scope': '/judo/m',
            'display': 'standalone', 'background_color': '#f1f5f9', 'theme_color': '#1e3a8a',
            'icons': [{'src': '/web/static/img/odoo-icon-192x192.png', 'sizes': '192x192', 'type': 'image/png'}],
        }
        return request.make_response(json.dumps(data), headers=[('Content-Type', 'application/manifest+json')])

    @http.route('/judo/m/company/<string:cid>', type='http', auth='none')
    @_mobile
    def set_company(self, cid, next='/judo/m', **kw):
        self._check()
        allowed = request.env.user.company_ids
        value = 'all' if cid == 'all' and len(allowed) > 1 else (cid if cid.isdigit() and int(cid) in allowed.ids else '')
        # Redirection limitée à l'interface mobile (pas de redirection ouverte).
        target = next if next.startswith('/judo/m') and not next.startswith('//') else '/judo/m'
        response = request.redirect(target, 303)
        if value:
            response.set_cookie('judo_cid', value, max_age=365 * 24 * 3600, httponly=True,
                                samesite='Lax', secure=request.httprequest.is_secure)
        return response

    @http.route('/judo/m', type='http', auth='none')
    @_mobile
    def home(self, year='', month='', **kw):
        """Même tableau de bord que le back-office (modèle judo.promoter.dashboard), une synthèse par société active."""
        self._check()
        env = request.env
        this_year = fields.Date.today().year
        try:
            yr = int(year)
        except (TypeError, ValueError):
            yr = this_year
        if not 2000 <= yr <= 2100:
            yr = this_year
        mo = month if month in [str(i) for i in range(1, 13)] else ''
        options = ''.join(
            f'<option value="{y}"{" selected" if y == yr else ""}>{y}</option>' for y in range(this_year, this_year - 6, -1))
        month_options = '<option value="">Toute l\'année</option>' + ''.join(
            f'<option value="{n}"{" selected" if str(n) == mo else ""}>{escape(l)}</option>' for n, l in MONTHS_FR)
        style = 'flex:1;padding:10px;border-radius:8px;border:1px solid #cbd5e1;font-size:16px'
        selector = (f'<form class="s" method="get"><select name="year" style="{style}" onchange="this.form.submit()">{options}</select>'
                    f'<select name="month" style="{style}" onchange="this.form.submit()">{month_options}</select></form>')
        period = f'{dict(MONTHS_FR)[int(mo)]} {yr}' if mo else str(yr)
        blocks = []
        companies = env.companies
        for company in companies:
            dash = env['judo.promoter.dashboard'].with_company(company).new(
                {'company_id': company.id, 'year': yr, 'month': mo or False})
            title = f'<h2>{escape(company.name)} — {period}</h2>' if len(companies) > 1 else f'<h2>Synthèse {period}</h2>'
            # str() : sinon str + Markup échappe le titre (le <h2> s'afficherait en clair).
            blocks.append(title + str(dash.overview_html or ''))
        body = (
            selector + ''.join(blocks) +
            '<h2>Accès rapides</h2>'
            '<a class="row" href="/judo/m/members?f=remind"><div class="t">Adhérents à relancer</div></a>'
            '<a class="row" href="/judo/m/members?f=unlicensed"><div class="t">Adhérents non licenciés</div></a>'
            '<a class="row" href="/judo/m/sessions"><div class="t">Séances et appel</div></a>'
            '<a class="row" href="/judo/m/payments"><div class="t">Derniers paiements</div></a>'
            '<a class="row" href="/judo/m/licenses"><div class="t">Sessions de licences</div></a>'
            '<a class="row" href="/judo/m/operations"><div class="t">Dépenses et salaires</div></a>'
        )
        return _page('Tableau de bord', body)

    @http.route('/judo/m/members', type='http', auth='none')
    @_mobile
    def members(self, q='', f='', **kw):
        self._check()
        domain = [('active', '=', True)]
        if q:
            domain.append(('name', 'ilike', q))
        members = request.env['judo.member'].search(domain, limit=300)
        if f == 'remind':
            members = members.filtered('is_to_remind')
        elif f == 'licensed':
            members = members.filtered('is_licensed_current_year')
        elif f == 'unlicensed':
            members = members.filtered(lambda m: not m.is_licensed_current_year)
        chips = ''.join(
            f'<a href="/judo/m/members?f={k}" style="margin-right:8px;font-size:13px">{escape(l)}</a>'
            for k, l in (('', 'Tous'), ('remind', 'À relancer'), ('licensed', 'Licenciés'), ('unlicensed', 'Non licenciés')))
        body = (f'<form class="s" method="get"><input name="q" value="{escape(q)}" placeholder="Rechercher un adhérent"/>'
                f'<input type="hidden" name="f" value="{escape(f)}"/><button>OK</button></form>'
                f'<div style="margin-bottom:8px">{chips}</div>'
                f'<div style="font-size:13px;color:#64748b;margin-bottom:6px">{len(members)} résultat(s)</div>'
                + ''.join(self._member_row(m) for m in members))
        return _page('Adhérents', body, '/judo/m/members')

    @http.route('/judo/m/member/<int:member_id>', type='http', auth='none')
    @_mobile
    def member(self, member_id, **kw):
        self._check()
        m = request.env['judo.member'].browse(member_id).exists()
        if not m:
            raise request.not_found()
        today = fields.Date.today()
        grade = dict(m._fields['current_grade'].selection).get(m.current_grade, '')
        statuses = m._get_month_status_for_year(today.year)
        label = {'paid': 'Payé', 'partial': 'Partiel', 'unpaid': 'Impayé', 'due_soon': 'Avant le 10',
                 'future': 'À venir', 'na': '-'}
        months = ''.join(
            f'<div class="m-{statuses[n]}"><b>{escape(l[:3])}</b><br/>{label[statuses[n]]}</div>' for n, l in MONTHS_FR)
        info = m.get_reminder_lines()
        unpaid = ''.join(
            f'<div class="kv"><span>{escape(ln["label"])}</span><b>{escape(ln["balance_fmt"])}</b></div>'
            for ln in info['lines']) or '<div class="kv"><span>Aucun impayé</span><b>✓</b></div>'
        pays = ''.join(
            f'<div class="kv"><span>{p.date.strftime("%d/%m/%Y")} · {escape(dict(p._fields["payment_reason"].selection).get(p.payment_reason, ""))}</span>'
            f'<b>{escape(_fmt_fcfa(p.amount))}</b></div>'
            for p in m.payment_ids.filtered(lambda p: p.state == 'confirmed').sorted('date', reverse=True)[:8])
        phone = m.parent_phone or m.phone
        wa = ''
        if phone:
            num = wa_number(phone, str(m.company_id.country_id.phone_code or 237))
            wa = (f'<a class="btn" href="tel:{escape(phone)}" style="background:#1e3a8a">Appeler</a>'
                  f'<a class="btn" href="https://wa.me/{num}">WhatsApp</a>')
        lic = _badge('Licencié', 'ok') if m.is_licensed_current_year else _badge('Non licencié', 'nt')
        body = (
            f'<div class="card"><div style="font-size:18px;font-weight:700">{escape(m.name)}</div>'
            f'<div style="margin:6px 0">{lic}</div>'
            f'<div class="kv"><span>Catégorie</span><span>{escape(m.category_id.name or "-")}</span></div>'
            f'<div class="kv"><span>Grade</span><span>{escape(grade)}</span></div>'
            f'<div class="kv"><span>Famille</span><span>{escape(m.family_id.name or "-")}</span></div>'
            f'<div class="kv"><span>N° licence</span><span>{escape(m.current_license_number or "-")}</span></div>'
            f'<div class="kv"><span>Cotisation mensuelle</span><span>{escape(_fmt_fcfa(m.monthly_fee))}</span></div>'
            f'<div class="kv"><span>Cotisation en cours</span><span>{escape(m.current_subscription_id.plan_id.name or "-")}</span></div>'
            + (f'<div class="kv"><span>Séances restantes</span><b>{m.sessions_left}</b></div>'
               if m.current_subscription_id.plan_type == 'sessions' else
               (f'<div class="kv"><span>Valable jusqu\'au</span><span>{m.current_subscription_id.end_date:%d/%m/%Y}</span></div>'
                if m.current_subscription_id.end_date else '')) +
            f'<div class="kv"><span>Parent</span><span>{escape(m.parent_name or "-")} {escape(phone or "")}</span></div>'
            f'{wa}</div>'
            f'<h2>Situation {today.year}</h2><div class="months">{months}</div>'
            f'<h2>À payer — {escape(info["total_due_fmt"])}</h2><div class="card">{unpaid}</div>'
            f'<h2>Derniers paiements</h2><div class="card">{pays or "<div class=kv>Aucun</div>"}</div>'
        )
        return _page(m.name, body, '/judo/m/members')

    @http.route('/judo/m/families', type='http', auth='none')
    @_mobile
    def families(self, q='', **kw):
        self._check()
        domain = [('name', 'ilike', q)] if q else []
        fams = request.env['judo.family'].search(domain, limit=200)
        rows = ''.join(
            f'<a class="row" href="/judo/m/family/{f.id}"><div class="t">{escape(f.name)}</div>'
            f'<div class="s">{f.member_count} enfant(s) · À relancer : {escape(_fmt_fcfa(f.total_reminder_due))}</div></a>'
            for f in fams)
        body = (f'<form class="s" method="get"><input name="q" value="{escape(q)}" placeholder="Rechercher une famille"/>'
                f'<button>OK</button></form>{rows}')
        return _page('Familles', body, '/judo/m/families')

    @http.route('/judo/m/family/<int:family_id>', type='http', auth='none')
    @_mobile
    def family(self, family_id, **kw):
        self._check()
        f = request.env['judo.family'].browse(family_id).exists()
        if not f:
            raise request.not_found()
        kids = ''.join(self._member_row(m) for m in f.member_ids.filtered('active'))
        body = (f'<div class="card"><div style="font-size:18px;font-weight:700">{escape(f.name)}</div>'
                f'<div class="kv"><span>Total à relancer</span><b>{escape(_fmt_fcfa(f.total_reminder_due))}</b></div>'
                f'<div class="kv"><span>Total appelé</span><span>{escape(_fmt_fcfa(f.total_due))}</span></div>'
                f'<div class="kv"><span>Total payé</span><span>{escape(_fmt_fcfa(f.total_paid))}</span></div></div>'
                f'<h2>Situation par enfant</h2>{kids}')
        return _page(f.name, body, '/judo/m/families')

    @http.route('/judo/m/licenses', type='http', auth='none')
    @_mobile
    def licenses(self, **kw):
        self._check()
        sessions = request.env['judo.license.session'].search([], limit=50)
        state_label = dict(request.env['judo.license.session']._fields['state'].selection)
        rows = ''.join(
            f'<a class="row" href="/judo/m/license/{s.id}"><div class="t">{escape(s.name)}</div>'
            f'<div class="s">Saison {s.session_year} · {escape(state_label.get(s.state, ""))} · '
            f'Licence : {escape(_fmt_fcfa(s.fee_amount))}</div>'
            f'<div class="s">{s.licensed_count} licencié(s) sur {s.holder_count} · '
            f'Encaissé {escape(_fmt_fcfa(s.total_collected))} / {escape(_fmt_fcfa(s.total_expected))}</div></a>'
            for s in sessions)
        return _page('Sessions de licences', rows or '<div class="card">Aucune session.</div>', '/judo/m/licenses')

    @http.route('/judo/m/license/<int:session_id>', type='http', auth='none')
    @_mobile
    def license_session(self, session_id, **kw):
        self._check()
        s = request.env['judo.license.session'].browse(session_id).exists()
        if not s:
            raise request.not_found()
        rows = ''
        for h in s.holder_ids.sorted(lambda h: h.member_id.name or ''):
            if h.state == 'active':
                badge = _badge('Licencié', 'ok')
            elif h.payment_ok:
                badge = _badge('Payée', 'ok')
            else:
                badge = _badge('En attente', 'wa')
            due = '' if h.payment_ok else f' · Reste : {escape(_fmt_fcfa(h.balance))}'
            rows += (f'<a class="row" href="/judo/m/member/{h.member_id.id}"><div class="t">{escape(h.member_id.name)}</div>'
                     f'<div class="s">N° {escape(h.license_number or "-")}{due}</div>'
                     f'<div style="margin-top:6px">{badge}</div></a>')
        head = (f'<div class="card"><div style="font-size:18px;font-weight:700">{escape(s.name)}</div>'
                f'<div class="kv"><span>Validité</span><span>{s.date_from:%d/%m/%Y} au {s.date_to:%d/%m/%Y}</span></div>'
                f'<div class="kv"><span>Montant de la licence</span><span>{escape(_fmt_fcfa(s.fee_amount))}</span></div>'
                f'<div class="kv"><span>Licences actives</span><span>{s.licensed_count} / {s.holder_count}</span></div>'
                f'<div class="kv"><span>Encaissé</span><b>{escape(_fmt_fcfa(s.total_collected))}</b></div>'
                f'<div class="kv"><span>Prévu</span><span>{escape(_fmt_fcfa(s.total_expected))}</span></div></div>')
        return _page(s.name, head + '<h2>Adhérents</h2>' + (rows or '<div class="card">Aucun adhérent.</div>'), '/judo/m/licenses')

    @http.route('/judo/m/operations', type='http', auth='none')
    @_mobile
    def operations(self, t='', year='', month='', **kw):
        self._check()
        Op = request.env['judo.financial.operation']
        this_year = fields.Date.today().year
        try:
            yr = int(year)
        except (TypeError, ValueError):
            yr = this_year
        if not 2000 <= yr <= 2100:
            yr = this_year
        mo = month if month in [str(i) for i in range(1, 13)] else ''
        if mo:
            d_from = date(yr, int(mo), 1)
            d_to = date(yr, int(mo), calendar.monthrange(yr, int(mo))[1])
            period = f'{dict(MONTHS_FR)[int(mo)]} {yr}'
        else:
            d_from, d_to, period = date(yr, 1, 1), date(yr, 12, 31), str(yr)
        domain = [('date', '>=', d_from), ('date', '<=', d_to), ('state', '!=', 'cancelled')]
        if t in ('expense', 'salary'):
            domain.append(('operation_type', '=', t))
        ops = Op.search(domain, limit=200)
        all_paid = Op.search([('date', '>=', d_from), ('date', '<=', d_to), ('state', '=', 'paid')])
        exp = sum(all_paid.filtered(lambda o: o.operation_type == 'expense').mapped('amount'))
        sal = sum(all_paid.filtered(lambda o: o.operation_type == 'salary').mapped('amount'))
        cat = dict(Op._fields['category'].selection)
        st = {'draft': ('Brouillon', 'nt'), 'paid': ('Payée', 'ok')}
        rows = ''.join(
            f'<div class="row"><div class="t">{escape(o.name)} — {escape(_fmt_fcfa(o.amount))}</div>'
            f'<div class="s">{o.date:%d/%m/%Y} · {escape(cat.get(o.category, ""))}'
            f'{" · " + escape(o.employee_id.name) if o.employee_id else ""}</div>'
            f'<div style="margin-top:6px">{_badge(*st.get(o.state, (o.state, "nt")))}</div></div>'
            for o in ops)
        tabs = ''.join(
            f'<a href="/judo/m/operations?t={k}&amp;year={yr}&amp;month={mo}" style="margin-right:10px;font-size:14px;'
            f'{"font-weight:700" if k == t else ""}">{escape(l)}</a>'
            for k, l in (('', 'Tout'), ('expense', 'Dépenses'), ('salary', 'Salaires')))
        years = ''.join(
            f'<option value="{y}"{" selected" if y == yr else ""}>{y}</option>' for y in range(this_year, this_year - 6, -1))
        month_options = '<option value="">Toute l\'année</option>' + ''.join(
            f'<option value="{n}"{" selected" if str(n) == mo else ""}>{escape(l)}</option>' for n, l in MONTHS_FR)
        style = 'flex:1;padding:10px;border-radius:8px;border:1px solid #cbd5e1;font-size:16px'
        form = (f'<form class="s" method="get"><input type="hidden" name="t" value="{escape(t)}"/>'
                f'<select name="year" style="{style}" onchange="this.form.submit()">{years}</select>'
                f'<select name="month" style="{style}" onchange="this.form.submit()">{month_options}</select></form>')
        head = ('<div class="cards">'
                f'<div class="card"><small>Dépenses payées {period}</small><b>{escape(_fmt_fcfa(exp))}</b></div>'
                f'<div class="card"><small>Salaires payés {period}</small><b>{escape(_fmt_fcfa(sal))}</b></div></div>')
        return _page('Dépenses & salaires', form + head + f'<div style="margin-bottom:8px">{tabs}</div>'
                     + (rows or '<div class="card">Aucune opération.</div>'), '/judo/m/operations')

    # ------------------------------------------------------------------ Séances et appel (écriture)
    def _redirect(self, url):
        return request.redirect(url, 303)

    def _form(self, action, fields_, label, cls=''):
        inputs = ''.join(f'<input type="hidden" name="{k}" value="{escape(str(v))}"/>' for k, v in fields_.items())
        return (f'<form method="post" action="{action}" style="display:inline;margin:0">{inputs}'
                f'<input type="hidden" name="csrf_token" value="{request.csrf_token()}"/>'
                f'<button class="btn {cls}">{escape(label)}</button></form>')

    def _error_page(self, message):
        return _page('Erreur', f'<div class="card"><b>Action impossible</b><p>{escape(message)}</p>'
                               '<a class="btn gr" href="javascript:history.back()">Retour</a></div>', '/judo/m/sessions')

    @http.route('/judo/m/sessions', type='http', auth='none')
    @_mobile
    def sessions(self, **kw):
        self._check()
        env = request.env
        sessions = env['judo.session'].search([], limit=40)
        cats = env['judo.category'].search([])
        cat_opts = '<option value="">Toutes les catégories</option>' + ''.join(
            f'<option value="{c.id}">{escape(c.name)}</option>' for c in cats)
        new_form = (
            '<form method="post" action="/judo/m/session/new" class="card" style="margin-bottom:10px">'
            f'<input type="hidden" name="csrf_token" value="{request.csrf_token()}"/>'
            '<b>Nouvelle séance (appel)</b>'
            '<div style="display:flex;gap:6px;margin-top:8px">'
            f'<select name="category_id" style="flex:1;padding:10px;border-radius:8px;border:1px solid #cbd5e1;font-size:16px">{cat_opts}</select>'
            '<button class="btn" style="margin:0">Démarrer</button></div></form>')
        rows = ''.join(
            f'<a class="row" href="/judo/m/session/{s.id}"><div class="t">{escape(s.name)}</div>'
            f'<div class="s">{fields.Datetime.context_timestamp(s, s.date):%d/%m/%Y %H:%M} · {escape(s.category_id.name or "Toutes catégories")}'
            f' · {"Terminée" if s.state == "done" else "Appel en cours"}</div>'
            f'<div class="s">{s.present_count} présent(s) · {s.uncovered_count} hors cotisation</div></a>'
            for s in sessions)
        return _page('Séances', new_form + (rows or '<div class="card">Aucune séance.</div>'), '/judo/m/sessions')

    @http.route('/judo/m/session/new', type='http', auth='none', methods=['POST'])
    @_mobile
    def session_new(self, category_id='', **kw):
        self._check()
        env = request.env
        try:
            cat = env['judo.category'].browse(int(category_id)).exists() if category_id else env['judo.category']
            now = fields.Datetime.now()
            local = fields.Datetime.context_timestamp(env['judo.session'], now)
            session = env['judo.session'].create({
                'name': 'Séance du %s%s' % (local.strftime('%d/%m/%Y %H:%M'), f' - {cat.name}' if cat else ''),
                'company_id': env.company.id, 'date': now, 'category_id': cat.id or False, 'state': 'open',
            })
            session.action_load_members()
        except (AccessError, UserError, ValueError) as exc:
            return self._error_page(str(exc))
        return self._redirect(f'/judo/m/session/{session.id}')

    @http.route('/judo/m/session/<int:session_id>', type='http', auth='none')
    @_mobile
    def session_detail(self, session_id, q='', **kw):
        self._check()
        env = request.env
        s = env['judo.session'].browse(session_id).exists()
        if not s:
            raise request.not_found()
        base = f'/judo/m/session/{s.id}'
        done = s.state == 'done'
        lines = ''
        for a in s.attendance_ids.sorted(lambda a: (not a.present, a.member_id.name or '')):
            m = a.member_id
            sub = m.current_subscription_id
            if a.present:
                if a.uncovered:
                    badge = _badge('Hors cotisation', 'ko')
                elif a.consumed:
                    badge = _badge(f'Présent · {a.subscription_id.sessions_left} séance(s) restante(s)', 'ok')
                else:
                    badge = _badge('Présent · cotisation valide', 'ok')
            else:
                if sub and sub.plan_type == 'sessions':
                    info = f'{sub.sessions_left} séance(s) restante(s)'
                elif sub and sub.end_date:
                    info = f'valable jusqu\'au {sub.end_date:%d/%m/%Y}'
                elif sub:
                    info = sub.plan_id.name
                else:
                    info = 'aucune cotisation valide'
                badge = _badge('Absent', 'nt') + f'<span class="s">{escape(info)}</span>'
            action = '' if done else self._form(f'{base}/toggle', {'att_id': a.id},
                                                'Annuler' if a.present else 'Présent', 'gr' if a.present else '')
            lines += (f'<div class="row" id="a{a.id}"><div style="display:flex;justify-content:space-between;align-items:center;gap:8px">'
                      f'<div><div class="t">{escape(m.name)}</div><div>{badge}</div></div>{action}</div></div>')
        add = ''
        if not done:
            found = ''
            if q:
                cands = env['judo.member'].search([('name', 'ilike', q), ('active', '=', True)], limit=15) - s.attendance_ids.mapped('member_id')
                found = ''.join(
                    f'<div class="row"><div style="display:flex;justify-content:space-between;align-items:center">'
                    f'<span class="t">{escape(c.name)}</span>{self._form(f"{base}/add", {"member_id": c.id}, "Ajouter présent")}</div></div>'
                    for c in cands) or '<div class="card">Aucun adhérent trouvé.</div>'
            add = (f'<form class="s" method="get" action="{base}"><input name="q" value="{escape(q)}" '
                   'placeholder="Ajouter un adhérent absent de la liste"/><button>OK</button></form>' + found)
        controls = (
            '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px">'
            + ('' if done else self._form(f'{base}/action', {'do': 'load'}, 'Recharger la liste')
               + self._form(f'{base}/action', {'do': 'done'}, 'Terminer la séance', 'no'))
            + (self._form(f'{base}/action', {'do': 'open'}, 'Rouvrir') if done else '') + '</div>')
        head = (f'<div class="card"><div style="font-size:18px;font-weight:700">{escape(s.name)}</div>'
                f'<div class="kv"><span>Catégorie</span><span>{escape(s.category_id.name or "Toutes")}</span></div>'
                f'<div class="kv"><span>Présents</span><b>{s.present_count}</b></div>'
                f'<div class="kv"><span>Hors cotisation</span><b>{s.uncovered_count}</b></div></div>')
        return _page(s.name, head + controls + add + '<h2>Liste d\'appel</h2>' + (lines or '<div class="card">Liste vide : « Recharger la liste ».</div>'),
                     '/judo/m/sessions')

    @http.route('/judo/m/session/<int:session_id>/toggle', type='http', auth='none', methods=['POST'])
    @_mobile
    def session_toggle(self, session_id, att_id='', **kw):
        self._check()
        s = request.env['judo.session'].browse(session_id).exists()
        a = request.env['judo.attendance'].browse(int(att_id or 0)).exists()
        if not s or not a or a.session_id != s:
            raise request.not_found()
        try:
            if s.state == 'done':
                raise UserError('La séance est terminée.')
            vals = {'present': not a.present}
            if not a.present:
                vals.update({'source': 'manual', 'check_time': fields.Datetime.now()})
            a.write(vals)
        except (AccessError, UserError) as exc:
            return self._error_page(str(exc))
        return self._redirect(f'/judo/m/session/{s.id}#a{a.id}')

    @http.route('/judo/m/session/<int:session_id>/add', type='http', auth='none', methods=['POST'])
    @_mobile
    def session_add(self, session_id, member_id='', **kw):
        self._check()
        env = request.env
        s = env['judo.session'].browse(session_id).exists()
        m = env['judo.member'].browse(int(member_id or 0)).exists()
        if not s or not m:
            raise request.not_found()
        try:
            if s.state == 'done':
                raise UserError('La séance est terminée.')
            existing = s.attendance_ids.filtered(lambda a: a.member_id == m)
            if existing:
                existing.write({'present': True, 'source': 'manual', 'check_time': fields.Datetime.now()})
            else:
                env['judo.attendance'].create({'session_id': s.id, 'member_id': m.id, 'present': True,
                                               'source': 'manual', 'check_time': fields.Datetime.now()})
        except (AccessError, UserError) as exc:
            return self._error_page(str(exc))
        return self._redirect(f'/judo/m/session/{s.id}')

    @http.route('/judo/m/session/<int:session_id>/action', type='http', auth='none', methods=['POST'])
    @_mobile
    def session_action(self, session_id, do='', **kw):
        self._check()
        s = request.env['judo.session'].browse(session_id).exists()
        if not s:
            raise request.not_found()
        try:
            if do == 'load':
                s.action_load_members()
            elif do == 'done':
                s.action_done()
            elif do == 'open':
                s.action_open()
        except (AccessError, UserError) as exc:
            return self._error_page(str(exc))
        return self._redirect(f'/judo/m/session/{s.id}')

    @http.route('/judo/m/payments', type='http', auth='none')
    @_mobile
    def payments(self, **kw):
        self._check()
        pays = request.env['judo.payment'].search([('state', '=', 'confirmed')], limit=50)
        rows = ''.join(
            f'<div class="row"><div class="t">{escape(p.member_id.name)} — {escape(_fmt_fcfa(p.amount))}</div>'
            f'<div class="s">{p.date.strftime("%d/%m/%Y")} · {escape(dict(p._fields["payment_reason"].selection).get(p.payment_reason, ""))}'
            f' · {escape(dict(p._fields["method"].selection).get(p.method, ""))} · {escape(p.name or "")}</div></div>'
            for p in pays)
        return _page('Derniers paiements', rows or '<div class="card">Aucun paiement.</div>', '/judo/m/payments')
