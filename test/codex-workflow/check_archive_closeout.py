"""Exercise the installed archive closeout Hook on synthetic handoffs."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess

from desktop_fixture import MOCK_COORDINATOR, MOCK_TARGET, new_thread, turn


def exercise_archive_closeout(rpc, model, desktop, script, workdir, record, env):
    old = new_thread(rpc, workdir)['thread']['id']
    new = new_thread(rpc, workdir)['thread']['id']
    case = 'fixture-archive-closeout'
    calls_before = list(desktop.calls)

    def invoke(action, data=None, *, allowed=True, case_id=case):
        result = subprocess.run(
            ['/usr/bin/python3', '-B', str(script), action, case_id],
            input=json.dumps(data) if data is not None else '', env=env, cwd=workdir,
            capture_output=True, text=True, timeout=5,
        )
        assert (result.returncode == 0) == allowed, (action, result.stdout, result.stderr)
        if allowed and result.stdout.strip():
            return json.loads(result.stdout)

    def notice(thread):
        before = len(rpc.events)
        history = turn(rpc, model, thread, 'check archive closeout')
        assert len(history) == 1, 'advisory hook must allow the round to finish'
        return json.dumps(rpc.events[before:], ensure_ascii=False)

    assert case not in notice(old)
    invoke('cutover', {'actor': old, 'evidence': 'fixture switch without prepare'}, allowed=False)
    early = 'fixture-early-executor'
    prepared = {
        'task': 'fixture-archive-task', 'old': old, 'new': new, 'record': str(record),
        'targets': {
            old: {'scope': 'archive old coordinator', 'status': 'conditional',
                  'evidence': 'only planned cutover remains', 'checkpoint': 'fixture cutover'},
            MOCK_TARGET: {'scope': 'archive old executor', 'status': 'retained',
                          'evidence': 'still owns verification', 'checkpoint': 'verification handover'},
            MOCK_COORDINATOR: {'scope': 'archive second old executor', 'status': 'retained',
                               'evidence': 'final output pending', 'checkpoint': 'result received'},
            early: {'scope': 'archive finished executor', 'status': 'ready',
                    'evidence': 'handover verified', 'checkpoint': 'archive before cutover'},
        },
    }
    invoke('prepare', prepared)
    invoke('request', {'actor': old, 'target': early, 'status': 'sent',
                       'requester': old, 'evidence': 'previous verified request'})
    invoke('claim', {'actor': old, 'targets': [early]}, allowed=False)
    invoke('decision', {'actor': old, 'target': early, 'status': 'approved', 'evidence': 'user approved early target'})
    invoke('archive', {'actor': old, 'target': early, 'result': 'early archive reply', 'readback': 'early readback'})
    first = notice(old)
    assert case in first and old in first and MOCK_TARGET not in first, first
    assert case not in notice(old), 'an unchanged checkpoint must not repeat its warning'

    invoke('claim', {'actor': old, 'targets': [MOCK_TARGET]}, allowed=False)
    claim = {'actor': old, 'targets': [old]}
    with ThreadPoolExecutor(max_workers=2) as pool:
        def compete(_):
            return subprocess.run(
                ['/usr/bin/python3', '-B', str(script), 'claim', case],
                input=json.dumps(claim), env=env, cwd=workdir, capture_output=True, text=True, timeout=5,
            ).returncode
        results = list(pool.map(compete, range(2)))
    assert sorted(code == 0 for code in results) == [False, True], results
    second = 'competing-fixture'
    invoke('prepare', {**prepared, 'new': 'alternative-fixture-coordinator'}, case_id=second)
    invoke('claim', claim, allowed=False, case_id=second)

    # The client may already have accepted the request when the old round stops.
    invoke('cutover', {'actor': old, 'evidence': 'fixture recorded cutover'})
    invoke('claim', claim, allowed=False, case_id=second)
    stale = invoke('status', case_id=second)
    assert stale['task_owner'] == new and stale['owner'] == old, stale
    status = invoke('status')
    assert status['owner'] == new and status['targets'][old]['request']['status'] == 'claimed', status
    inherited = notice(new)
    assert case in inherited and new in inherited, inherited
    invoke('claim', {'actor': new, 'targets': [old]}, allowed=False)
    invoke('request', {'actor': new, 'target': old, 'status': 'sent', 'evidence': 'fixture client receipt'})
    assert case not in notice(new), 'a verified outgoing request is not missing'
    assert case not in notice(old), 'the old final after new adoption must not renew the request'

    # Both dependencies are cleared only after takeover. An approval covers one target.
    for target in (MOCK_TARGET, MOCK_COORDINATOR):
        invoke('update', {'actor': new, 'target': target, 'status': 'ready',
                          'evidence': 'fixture dependencies cleared', 'checkpoint': 'dependencies verified'})
    arrived = notice(new)
    assert case in arrived and MOCK_TARGET in arrived and MOCK_COORDINATOR in arrived, arrived
    invoke('claim', {'actor': old, 'targets': [MOCK_TARGET]}, allowed=False)
    invoke('claim', {'actor': new, 'targets': [MOCK_TARGET, MOCK_COORDINATOR]})
    for target in (MOCK_TARGET, MOCK_COORDINATOR):
        invoke('request', {'actor': new, 'target': target, 'status': 'sent', 'evidence': 'same batch receipt'})
    invoke('decision', {'actor': new, 'target': MOCK_TARGET, 'status': 'approved', 'evidence': 'user chose first only'})
    archive = {'actor': new, 'target': MOCK_COORDINATOR, 'result': 'synthetic archive reply',
               'readback': 'synthetic list-by-id proof'}
    invoke('archive', archive, allowed=False)
    invoke('archive', {**archive, 'target': MOCK_TARGET})
    targets = invoke('status')['targets']
    assert targets[MOCK_TARGET]['archive'] and targets[MOCK_COORDINATOR]['request']['status'] == 'sent', targets
    assert not targets[MOCK_COORDINATOR].get('decision'), targets
    assert case not in notice(new), 'the remaining separately sent target is awaiting its own decision'

    # Reproduce the new coordinator finishing first while the old final still omits the request.
    unrequested = 'fixture-rn-style-omission'
    invoke('prepare', {**prepared, 'task': 'fixture-rn-order', 'targets': {
        old: prepared['targets'][old], MOCK_TARGET: prepared['targets'][MOCK_TARGET],
    }}, case_id=unrequested)
    invoke('cutover', {'actor': old, 'evidence': 'fixture cutover with no request'}, case_id=unrequested)
    assert unrequested in notice(new)
    old_final = notice(old)
    assert unrequested in old_final and new in old_final and MOCK_TARGET not in old_final, old_final
    assert calls_before == desktop.calls, 'the plugin must not call desktop messaging or archival tools'
    print('PASS archive closeout: real Stop advisory, handoff ownership, concurrent claim, and partial approval', flush=True)
