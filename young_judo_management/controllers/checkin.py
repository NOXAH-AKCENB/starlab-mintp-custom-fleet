import hmac
import json
from datetime import timedelta

from odoo import SUPERUSER_ID, fields, http
from odoo.http import request


def _json(payload, status=200):
    return request.make_response(
        json.dumps(payload, ensure_ascii=False), status=status,
        headers=[('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store')])


class JudoCheckin(http.Controller):
    """Pointage biométrique : le terminal envoie l'identifiant de l'adhérent, la présence est enregistrée.

    POST /judo/api/checkin
      En-tête   X-Judo-Key : clé de la société (fiche société, onglet « Cotisations & pointage »)
      Corps     {"biometric_id": "123", "timestamp": "2026-12-01 18:05:00" (optionnel, UTC), "device": "porte-1" (optionnel)}
    """

    @http.route('/judo/api/checkin', type='http', auth='none', methods=['POST'], csrf=False)
    def checkin(self, **kw):
        env = request.env(user=SUPERUSER_ID)
        key = request.httprequest.headers.get('X-Judo-Key', '')
        company = None
        if key:
            for comp in env['res.company'].search([('judo_checkin_key', '!=', False)]):
                if hmac.compare_digest(comp.judo_checkin_key.encode(), key.encode()):
                    company = comp
                    break
        if not company:
            return _json({'ok': False, 'error': 'Clé invalide.'}, 401)
        try:
            data = json.loads(request.httprequest.get_data(as_text=True) or '{}')
        except ValueError:
            return _json({'ok': False, 'error': 'Corps JSON invalide.'}, 400)
        bio = str(data.get('biometric_id') or '').strip()
        if not bio:
            return _json({'ok': False, 'error': 'biometric_id manquant.'}, 400)
        member = env['judo.member'].search(
            [('company_id', '=', company.id), ('biometric_id', '=', bio), ('active', '=', True)], limit=1)
        if not member:
            return _json({'ok': False, 'error': 'Adhérent inconnu pour cet identifiant.'}, 404)

        when = fields.Datetime.now()
        if data.get('timestamp'):
            try:
                when = fields.Datetime.to_datetime(str(data['timestamp']))
            except (ValueError, TypeError):
                return _json({'ok': False, 'error': 'timestamp invalide (format AAAA-MM-JJ HH:MM:SS).'}, 400)

        # Séance en cours pour sa catégorie (±6 h) ; créée automatiquement si aucune n'est ouverte.
        Session = env['judo.session']
        sessions = Session.search([
            ('company_id', '=', company.id), ('state', '!=', 'done'),
            ('date', '>=', when - timedelta(hours=6)), ('date', '<=', when + timedelta(hours=6)),
            '|', ('category_id', '=', False), ('category_id', '=', member.category_id.id),
        ])
        session = min(sessions, key=lambda s: abs(s.date - when)) if sessions else Session.create({
            'name': 'Séance du %s (pointage)' % when.strftime('%d/%m/%Y %H:%M'),
            'company_id': company.id, 'date': when, 'category_id': member.category_id.id, 'state': 'open',
        })

        attendance = env['judo.attendance'].search(
            [('session_id', '=', session.id), ('member_id', '=', member.id)], limit=1)
        already = bool(attendance and attendance.present)
        if not attendance:
            attendance = env['judo.attendance'].create({
                'session_id': session.id, 'member_id': member.id, 'present': True,
                'source': 'biometric', 'check_time': when})
        elif not attendance.present:
            attendance.write({'present': True, 'source': 'biometric', 'check_time': when})

        sub = attendance.subscription_id
        return _json({
            'ok': True,
            'already_checked_in': already,
            'member': member.name,
            'session': session.name,
            'covered': not attendance.uncovered,
            'subscription': sub.name if sub else None,
            'subscription_type': sub.plan_type if sub else None,
            'sessions_left': sub.sessions_left if sub and sub.plan_type == 'sessions' else None,
            'valid_until': fields.Date.to_string(sub.end_date) if sub and sub.end_date else None,
            'warning': 'Cotisation expirée ou séances épuisées : présence enregistrée comme impayé.'
                       if attendance.uncovered else None,
        })
