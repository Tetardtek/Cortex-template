"""Ce que la brique des brouillons reçoit du BSI de CETTE instance — `core.questions.Contrat`.

Tout se lit et s'écrit sur la session du geste, jamais sur le dépôt partagé : ce que cette
session ne prouve pas est refusé. `claim_d_ici(sess_id)`, donné par le moteur, dit si la base
d'ici fait autorité sur un claim ; la copie locale d'un claim d'une autre machine peut être
périmée, elle n'est pas une preuve.
"""

from __future__ import annotations

import logging

log = logging.getLogger('brain-brouillons')


def contrat(claim_d_ici, instance: str):
    """Le contrat réel : registre (`claims`, `claims_archive`), signaux (`signals`,
    `signals_archive`) et émetteur (le BSI du CORE posé sur la session, sans les claims du
    réseau)."""
    from core.bsi import BSI
    from core.questions import ClaimResolu, Contrat, SignalConnu, VerificationImpossible

    def claim(session, sess_id: str):
        """`None` : absent des deux tables. Une panne n'est pas une absence. Un archivé
        n'agit jamais."""
        try:
            if not claim_d_ici(sess_id):
                raise VerificationImpossible("claim d'une autre machine : sa copie ici n'est pas une preuve")
            for table in ('claims', 'claims_archive'):
                r = session.query_one(f'SELECT status, agent_session, parent_sess FROM {table} '
                                      'WHERE sess_id = %s', (sess_id,))
                if r:
                    # Des blancs ne sont ni une identité ni « pas de parent » : illisible, refusé.
                    identite, parent = r.get('agent_session') or None, r.get('parent_sess') or None
                    if any(v is not None and not str(v).strip() for v in (identite, parent)):
                        raise VerificationImpossible('identité ou filiation illisible au registre')
                    return ClaimResolu(sess_id, identite, table == 'claims' and r.get('status') == 'open',
                                       parent)
            return None
        except VerificationImpossible:
            raise
        except Exception as exc:                              # noqa: BLE001
            log.warning('registre illisible (%s)', type(exc).__name__)
            raise VerificationImpossible('registre illisible') from exc

    def signal(session, sig_id: str):
        try:
            for table in ('signals', 'signals_archive'):
                r = session.query_one(f'SELECT to_sess, type, payload FROM {table} WHERE sig_id = %s',
                                      (sig_id,))
                if r:
                    return SignalConnu(r['to_sess'], r['type'], r['payload'])
            return None
        except Exception as exc:                              # noqa: BLE001
            log.warning('signaux illisibles (%s)', type(exc).__name__)
            raise VerificationImpossible('signaux illisibles') from exc

    class Emetteur:
        def __init__(self, session) -> None:
            self._bsi = BSI(session)

        def emettre(self, sig_id, *, de, pour, type_, payload, projet):
            try:
                d_ici = claim_d_ici(pour)
            except Exception as exc:                          # noqa: BLE001 — la posture de la machine, illisible
                log.warning('destinataire invérifiable (%s)', type(exc).__name__)
                raise VerificationImpossible('destinataire invérifiable') from exc
            if not d_ici:
                raise VerificationImpossible("destinataire d'une autre machine")
            self._bsi.emettre(de=de, pour=pour, type_=type_, payload=payload, projet=projet, sig_id=sig_id)

        def accuser(self, sig_id, *, par):
            self._bsi.accuser(sig_id, par)

    return Contrat(claim, Emetteur, signal, instance)
