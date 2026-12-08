"""Check outgoing task packets for explicitly registered Codex coordinators."""

from argparse import ArgumentTypeError
from hashlib import sha256
import json
import os
import re
import sys

from codex_compact import identifier, session_dir

PREFIX = 'mcp__codex_app__'
DESTINATIONS = {PREFIX + 'send_message_to_thread': 'threadId', PREFIX + 'create_thread': 'target'}
OTHER_DISPATCH = {PREFIX + 'fork_thread', PREFIX + 'handoff_thread'}
PACKET_OPEN = re.compile(r'^```workflow-dispatch[ \t]*\r?$', re.M)
PACKET = re.compile(r'^```workflow-dispatch[ \t]*\r?\n(.*?)\r?\n^```[ \t]*\r?$', re.M | re.S)
LEGACY_EVENTS = {'completed', 'stopped', 'blocked'}
REPORTING_EVENTS = LEGACY_EVENTS | {'stage_completed'}
REPORTING_MODE_FIELDS = {'mode', 'authorization', 'entry', 'source'}
HANDOFF_ROLE = '候选统筹'
ROLES = {
    '开发执行者', '技术审查者', '独立验证者', '独立监督者',
    '产品执行者', '设计执行者', '文档执行者', HANDOFF_ROLE,
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def field(obj, key):
    value = obj.get(key)
    require(isinstance(value, str) and value.strip(), f'缺少 {key}')
    return value


def section(obj, key):
    value = obj.get(key)
    require(isinstance(value, dict), f'缺少 {key}')
    return value


def validate_reporting_mode(reporting, expected, role, label='回传'):
    for key in ('mode', 'authorization', 'entry'):
        require(field(reporting, key) == field(expected, key), f'{label}的 {key} 与登记不符')
    if role == HANDOFF_ROLE:
        require(reporting['mode'] == 'read-only', '候选统筹核验只允许只读查收')
    if reporting['mode'] == 'active':
        require(reporting['authorization'] == 'approved'
                and field(reporting, 'source') == field(expected, 'source'), f'{label}须匹配已登记授权出处')
    else:
        require(reporting['mode'] == 'read-only' and reporting['authorization'] in {'pending', 'not-enabled'}
                and 'source' not in reporting, f'{label}为只读时须明确主动回传待答或未启用')


def validate_reporting(reporting, expected, role):
    require(field(reporting, 'deliverable') == field(expected, 'deliverable'), '回传 deliverable 与登记不符')
    events = reporting.get('events')
    registered_events = expected.get('events')
    per_event_recipient = isinstance(registered_events, dict) and 'recipient' not in expected
    if per_event_recipient:
        require('recipient' not in reporting, '报文须按登记逐事件填写接收人')
    else:
        require(field(reporting, 'recipient') == field(expected, 'recipient'), '回传 recipient 与登记不符')

    if isinstance(registered_events, dict):
        require(isinstance(events, dict) and events.keys() == registered_events.keys() == REPORTING_EVENTS,
                '回传事件须匹配登记，并分别列出阶段完成、整项完成、中止及实质阻塞')
        require(REPORTING_MODE_FIELDS.isdisjoint(reporting) and REPORTING_MODE_FIELDS.isdisjoint(expected),
                '按事件登记时须分别填写各事件的回传方式、入口及授权')
        event_fields = REPORTING_MODE_FIELDS | {'recipient'} if per_event_recipient else REPORTING_MODE_FIELDS
        for event in sorted(REPORTING_EVENTS):
            actual = section(events, event)
            registered = section(registered_events, event)
            require(actual.keys() <= event_fields and registered.keys() <= event_fields,
                    f'回传事件 {event} 含未知字段')
            if per_event_recipient:
                require(field(actual, 'recipient') == field(registered, 'recipient'),
                        f'回传事件 {event} 的接收人与登记不符')
            require(registered.get('mode') != 'read-only' or 'source' not in registered,
                    f'只读回传事件 {event} 须省略授权出处')
            validate_reporting_mode(actual, registered, role, f'回传事件 {event}')
        return

    # Keep the registered legacy packet shape for in-flight tasks.
    require(isinstance(events, list) and all(isinstance(event, str) for event in events)
            and LEGACY_EVENTS.issubset(events) and events == registered_events,
            '回传事件须匹配登记，并含完成、中止及新实质阻塞')
    validate_reporting_mode(reporting, expected, role)


def split_prompt(prompt):
    blocks = list(PACKET.finditer(prompt))
    require(len(PACKET_OPEN.findall(prompt)) == len(blocks) == 1,
            '工具提示须含一段完整的 workflow-dispatch 校验块')
    block = blocks[0]
    before = prompt[:block.start()].rstrip('\r\n')
    after = prompt[block.end():].lstrip('\r\n')
    body = '\n\n'.join(part for part in (before, after) if part)
    require(body.strip(), '派单须保留执行者可读的任务正文')
    packet = json.loads(block[1])
    require(isinstance(packet, dict), '派单段须为 JSON 对象')
    return packet, body


def match_route(args, routes, destination, role, work_item):
    target = field(args, destination) if destination == 'threadId' else section(args, destination)
    matches = [route for route in routes if isinstance(route, dict)
               and route.get(destination) == target and route.get('role') == role]
    if destination == 'threadId':
        matches = [route for route in matches if route.get('hostId') == args.get('hostId')]
    elif len(matches) > 1:
        items = [identifier(field(route, 'workItem')) for route in matches]
        require(len(items) == len(set(items)), '同一创建目标与身份下的 workItem 必须唯一')
        matches = [route for route in matches if route['workItem'] == work_item]
    require(len(matches) == 1, '派单目标、身份和工作项须匹配唯一登记路线')
    route = matches[0]
    route_item = identifier(field(route, 'workItem')) if 'workItem' in route else None
    require(work_item == route_item, 'workItem 与目标会话或创建路线的登记不符')
    if destination == 'threadId':
        default = 'active' if route_item is None else None
        require(route.get('bindingState', default) == 'active', '派单只允许使用生效的会话绑定')
    return route


def validate(args, policy, destination):
    packet, body = split_prompt(field(args, 'prompt'))
    for key in ('task', 'version'):
        require(field(packet, key) == field(policy, key), f'{key} 与登记不符')
    role = field(packet, 'role')
    require(role in ROLES, '填写本次执行身份')
    routes = policy.get('routes')
    require(isinstance(routes, list), '登记缺少 routes')
    work_item = identifier(field(packet, 'workItem')) if 'workItem' in packet else None
    route = match_route(args, routes, destination, role, work_item)
    validate_reporting(section(packet, 'reporting'), section(route, 'reporting'), role)
    checkpoint = section(packet, 'checkpoint')
    expected_checkpoint = section(route, 'checkpoint')
    for key in ('owner', 'trigger', 'entry'):
        require(field(checkpoint, key) == field(expected_checkpoint, key), f'检查点 {key} 与登记不符')
    # The operator confirms the trigger is independent when registering. Dispatch cannot change it.
    return body, route


def reserve_creation(directory, task, route):
    # A claim records an attempted dispatch, never proof that the tool created a chat.
    attempt = identifier(field(route, 'createAttempt'))
    key = json.dumps([task, route['workItem'], route['role'], attempt], ensure_ascii=False)
    digest = sha256(key.encode()).hexdigest()
    directory.mkdir(mode=0o700, exist_ok=True)
    try:
        fd = os.open(directory / digest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError('本次创建已放行。先回读创建回执和现有会话，再由获准配置者处理该路线') from None
    os.close(fd)


def check(event):
    tool = event.get('tool_name')
    if tool not in DESTINATIONS and tool not in OTHER_DISPATCH:
        return
    session = identifier(field(event, 'session_id'))
    policy_path = session_dir('codex', session).parent.parent / 'dispatch' / (session + '.json')
    try:
        with policy_path.open(encoding='utf-8') as file:
            policy = json.load(file)
    except FileNotFoundError:
        return
    require(isinstance(policy, dict) and policy.get('coordinator') == session, '统筹登记与会话不符')
    require(tool in DESTINATIONS, '已启用的统筹须通过创建或向现有会话发送任务包派单')
    args = section(event, 'tool_input')
    destination = DESTINATIONS[tool]
    body, route = validate(args, policy, destination)
    if destination == 'target' and 'workItem' in route:
        reserve_creation(policy_path.parent / 'create-attempts', policy['task'], route)
    return {**args, 'prompt': body}


def main():
    try:
        updated = check(json.load(sys.stdin))
        if updated is not None:
            print(json.dumps({'hookSpecificOutput': {
                'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                'updatedInput': updated,
            }}, ensure_ascii=False))
    except (OSError, ValueError, TypeError, ArgumentTypeError) as error:
        reason = str(error) if isinstance(error, ValueError) else '无法读取派单登记或正文'
        print(json.dumps({'hookSpecificOutput': {
            'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
            'permissionDecisionReason': f'派单校验未通过：{reason}',
        }}, ensure_ascii=False))


if __name__ == '__main__':
    main()
