"""Record Codex handoff closeout and surface scoped, advisory Stop notices."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from codex_compact import identifier, readable_record, session_dir

READINESS = {'ready', 'conditional', 'retained', 'unknown'}
STATE_SCHEMA = 1


def require(condition, message):
    if not condition:
        raise ValueError(message)


def object_value(value, name):
    require(isinstance(value, dict), f'{name} must be an object.')
    return value


def field(data, name):
    value = data.get(name)
    require(isinstance(value, str) and value.strip(), f'{name} must be a nonempty string.')
    return value


def id_field(data, name):
    return identifier(field(data, name))


def choice(data, name, allowed):
    value = field(data, name)
    require(value in allowed, f'{name} must be one of {", ".join(sorted(allowed))}.')
    return value


def store_directory():
    return session_dir('codex', 'archive-closeout').parent.parent / 'archive-closeout'


def read_state(directory):
    try:
        with (directory / 'cases.json').open(encoding='utf-8') as file:
            state = object_value(json.load(file), 'state')
    except FileNotFoundError:
        return {'schema': STATE_SCHEMA, 'cases': {}}
    require(state.get('schema') == STATE_SCHEMA, 'Unsupported archive closeout state schema.')
    object_value(state.get('cases'), 'cases')
    return state


@contextmanager
def edit_state(directory):
    try:
        import fcntl
    except ImportError as error:
        raise ValueError('Archive closeout requires a host with flock support.') from error
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = read_state(directory)
        before = deepcopy(state)
        yield state
        if state != before:
            with NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as file:
                pending = Path(file.name)
                try:
                    json.dump(state, file, ensure_ascii=False, sort_keys=True)
                    file.flush()
                    os.fsync(file.fileno())
                    file.close()
                    pending.replace(directory / 'cases.json')
                finally:
                    pending.unlink(missing_ok=True)


def get_case(state, case_id):
    case = state['cases'].get(case_id)
    require(isinstance(case, dict), 'Archive closeout case is not prepared.')
    return case


def task_owner(state, task):
    owners = {case['owner'] for case in state['cases'].values()
              if case['task'] == task and case['cutover'] is not None}
    require(len(owners) <= 1, 'Published handoffs disagree on the current task owner.')
    return next(iter(owners), None)


def get_target(case, target_id):
    target = case['targets'].get(target_id)
    require(isinstance(target, dict), 'Target session is outside this handoff scope.')
    return target


def assessment(data):
    return {
        'status': choice(data, 'status', READINESS),
        'evidence': field(data, 'evidence'),
        'checkpoint': field(data, 'checkpoint'),
    }


def prepare(state, case_id, data):
    old = id_field(data, 'old')
    new = id_field(data, 'new')
    require(old != new, 'Old and new coordinator IDs must differ.')
    record = Path(field(data, 'record'))
    require(readable_record(record), 'Provide an absolute path to a readable handoff record.')
    inputs = object_value(data.get('targets'), 'targets')
    require(old in inputs and new not in inputs, 'Targets must include the old coordinator and exclude the new one.')
    targets = {}
    for key, value in inputs.items():
        target = object_value(value, 'target')
        targets[identifier(key)] = {'scope': field(target, 'scope'), **assessment(target)}

    scope = {key: target['scope'] for key, target in targets.items()}
    task = id_field(data, 'task')
    existing = state['cases'].get(case_id)
    if existing is not None:
        existing_scope = {key: target['scope'] for key, target in existing['targets'].items()}
        require((task, old, new, str(record), scope) ==
                (existing['task'], existing['old'], existing['new'], existing['record'], existing_scope),
                'The prepared case already has another identity or target scope.')
        return existing

    require(task_owner(state, task) in (None, old), 'The prepared old coordinator no longer owns this task.')
    for prior in state['cases'].values():
        if prior['task'] == task and prior['owner'] == old and prior['cutover'] is not None:
            require(not (targets.keys() & prior['targets'].keys()),
                    'Carry targets already tracked in an earlier case through that original case.')

    case = {
        'id': case_id, 'task': task, 'old': old, 'new': new, 'owner': old,
        'record': str(record), 'cutover': None, 'targets': targets,
    }
    state['cases'][case_id] = case
    return case


def cutover(state, case, actor, data):
    require(actor == case['old'], 'Only the prepared old coordinator can record this cutover.')
    point = {'actor': actor, 'evidence': field(data, 'evidence')}
    if case['cutover'] is not None:
        require(case['cutover'] == point, 'Cutover already recorded with another reference.')
        return
    require(case['owner'] == actor, 'The old coordinator no longer owns this case.')
    prior_cases = [prior for prior in state['cases'].values()
                   if prior['task'] == case['task'] and prior['cutover'] is not None]
    require(task_owner(state, case['task']) in (None, actor),
            'The prepared old coordinator no longer owns this task.')
    case['cutover'] = point
    case['owner'] = case['new']
    for prior in prior_cases:
        prior['owner'] = case['new']


def update(case, actor, data):
    target = get_target(case, id_field(data, 'target'))
    target.update(assessment(data))


def prior_request_case(state, case, target_id):
    for other in state['cases'].values():
        if other['id'] == case['id'] or other['task'] != case['task']:
            continue
        target = other['targets'].get(target_id)
        if target and ('decision' in target or 'archive' in target or
                       target.get('request', {}).get('status') in {'claimed', 'sent'}):
            return identifier(other['id'])
    return None


def claim(state, case, actor, data):
    targets = data.get('targets')
    require(isinstance(targets, list) and targets and all(isinstance(key, str) for key in targets),
            'targets must be a nonempty list of session IDs.')
    require(len(set(targets)) == len(targets), 'Target session IDs must be unique.')
    selected = [get_target(case, identifier(key)) for key in targets]
    for key, target in zip(targets, selected):
        require(key != actor or case['cutover'] is None and target['status'] == 'conditional',
                'The pre-cutover request for the active coordinator must be conditional.')
        require(target['status'] in {'ready', 'conditional'},
                'Target does not have a current ready or conditional assessment.')
        require('decision' not in target and 'archive' not in target,
                'Target already has a recorded user decision or archive result.')
        prior = target.get('request')
        require(prior is None or prior['status'] == 'not_sent',
                'Target already has a request claim or received request. Check that request before retrying.')
        earlier = prior_request_case(state, case, key)
        require(earlier is None, f'This target has request or decision evidence in case {earlier}. Check it first.')
    for target in selected:
        target['request'] = {'actor': actor, 'status': 'claimed'}


def request(case, actor, data):
    target = get_target(case, id_field(data, 'target'))
    prior = target.get('request')
    status = choice(data, 'status', {'sent', 'not_sent'})
    evidence = field(data, 'evidence')
    if prior is None:
        require(status == 'sent', 'Record a request claim before a not-sent outcome.')
        target['request'] = {'actor': id_field(data, 'requester'), 'status': status,
                             'evidence': evidence, 'recorded_by': actor}
        return
    if prior['status'] == status and prior.get('evidence') == evidence:
        return
    require(prior['status'] == 'claimed', 'Request outcome is already recorded.')
    target['request'] = {**prior, 'status': status, 'evidence': evidence, 'recorded_by': actor}


def decision(case, actor, data):
    target = get_target(case, id_field(data, 'target'))
    value = {'status': choice(data, 'status', {'approved', 'declined'}),
             'evidence': field(data, 'evidence'), 'recorded_by': actor}
    require('archive' not in target or target.get('decision') == value,
            'Preserve the decision associated with the recorded archive.')
    target['decision'] = value


def archive(case, actor, data):
    target = get_target(case, id_field(data, 'target'))
    require(data['target'] != actor, 'The current coordinator cannot record archiving their active session.')
    require(target['status'] == 'ready', 'Record a verified ready assessment before recording the archive.')
    require(target.get('decision', {}).get('status') == 'approved', 'Record the verified user decision first.')
    value = {'result': field(data, 'result'), 'readback': field(data, 'readback'), 'recorded_by': actor}
    require('archive' not in target or target['archive'] == value, 'Archive result is already recorded.')
    target['archive'] = value


ACTIONS = {
    'update': update,
    'request': request, 'decision': decision, 'archive': archive,
}


def apply_action(state, operation, case_id, data):
    if operation == 'prepare':
        return prepare(state, case_id, data)
    case = get_case(state, case_id)
    actor = id_field(data, 'actor')
    if operation == 'cutover':
        cutover(state, case, actor, data)
    else:
        published_owner = task_owner(state, case['task'])
        current = actor == case['owner'] and published_owner in (None, actor)
        # Reconcile an outstanding attempt from an abandoned candidate's case.
        reconciling = (operation == 'request' and published_owner == actor and not current and
                       'request' in get_target(case, id_field(data, 'target')))
        require(current or reconciling, 'Only the current coordinator can update this case.')
        if operation == 'claim':
            claim(state, case, actor, data)
        else:
            ACTIONS[operation](case, actor, data)
    return case


def pending_reason(target):
    if 'archive' in target or 'decision' in target or target['status'] == 'retained':
        return None
    prior = target.get('request', {}).get('status')
    if prior == 'sent':
        return None
    if prior == 'claimed':
        return '原申请结果待核'
    if target['status'] == 'unknown':
        return '归档条件待复核'
    if target['status'] == 'conditional':
        return '条件申请证据待核'
    return '申请证据待核'


def pending_notices(state, session, *, record=False):
    lines = []
    for key, case in sorted(state['cases'].items()):
        owner = case['owner']
        if owner != session and (case['old'] != session or owner != case['new']):
            continue
        if task_owner(state, case['task']) not in (None, owner):
            continue
        case_id = identifier(key)
        owner = identifier(owner)
        cutover_done = case['cutover'] is not None
        targets = []
        for key, target in sorted(case['targets'].items()):
            if key == owner and cutover_done:
                continue
            reason = pending_reason(target)
            if reason:
                earlier = prior_request_case(state, case, key)
                if earlier:
                    reason = f'既有申请或决定待核，见交接 {earlier}'
                targets.append((identifier(key), reason, target['checkpoint']))
        if not targets:
            continue
        # Use only validated identifiers and fixed labels in the UI.
        signature = sha256(json.dumps([owner, cutover_done, targets]).encode()).hexdigest()
        notices = case.get('notices', {})
        if signature == notices.get(session):
            continue
        if record:
            case['notices'] = {**notices, session: signature}
        phase = '切换后复核' if cutover_done else '切换前复核'
        pending = '、'.join(f'{key}（{reason}）' for key, reason, _ in targets[:6])
        if len(targets) > 6:
            pending += f'，另有 {len(targets) - 6} 项'
        lines.append(f'交接 {case_id}，{phase}，办理会话 {owner}，{pending}。')
        if len(lines) == 4:
            break
    return lines


def stop(directory):
    try:
        event = object_value(json.load(sys.stdin), 'hook event')
        if event.get('hook_event_name') != 'Stop':
            return
        session = id_field(event, 'session_id')
        state = read_state(directory)
        pending = pending_notices(state, session)
    except (ValueError, TypeError, KeyError, OSError, argparse.ArgumentTypeError):
        # An unreadable record cannot prove a pending case belongs to this session.
        return
    if not pending:
        return
    try:
        with edit_state(directory) as state:
            pending = pending_notices(state, session, record=True)
    except (ValueError, TypeError, KeyError, OSError, argparse.ArgumentTypeError):
        pending = ['归档检查记录暂无法更新。请通过接管记录人工复核。']
    if pending:
        message = '归档检查待办。' + ''.join(pending)
        message += '请按登记的检查点和原申请证据人工确认。'
        print(json.dumps({'systemMessage': message}, ensure_ascii=False))


def main():
    directory = store_directory()
    if len(sys.argv) == 1:
        stop(directory)
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('prepare', 'status', 'cutover', 'claim', *ACTIONS))
    parser.add_argument('case', type=identifier)
    args = parser.parse_args()
    try:
        if args.operation == 'status':
            state = read_state(directory)
            case = get_case(state, args.case)
        else:
            data = object_value(json.load(sys.stdin), 'command input')
            with edit_state(directory) as state:
                case = apply_action(state, args.operation, args.case, data)
    except (ValueError, TypeError, KeyError, OSError, argparse.ArgumentTypeError) as error:
        parser.exit(2, f'Archive closeout: {error}\n')
    result = {key: value for key, value in case.items() if key != 'notices'}
    result['task_owner'] = task_owner(state, case['task']) or case['owner']
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
