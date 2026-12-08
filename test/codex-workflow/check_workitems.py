"""Exercise numbered routes through the bundled app-server and desktop bridge."""
import json

from desktop_fixture import CREATE, MOCK_TARGET, TOOL, new_thread


def exercise_work_items(rpc, desktop, send, packet, path, policy, sample, cwd):
    task = {key: sample[key] for key in ('task', 'version')}
    route = {key: sample[key] for key in ('role', 'reporting', 'checkpoint')}
    creation = {'target': {'type': 'projectless'}}
    calendar = {**route, 'workItem': 'rn-calendar'}
    picker = {**route, 'workItem': 'rn-date-time-picker'}
    legacy = {**route, 'role': '技术审查者'}
    routes = [
        {**creation, **calendar, 'createAttempt': 'calendar-original'},
        {**creation, **picker, 'createAttempt': 'picker-original'},
        {**creation, **legacy},
    ]
    candidate = new_thread(rpc, cwd)['thread']['id']
    old_address = {'threadId': MOCK_TARGET}
    picker_address = {'threadId': candidate, 'hostId': 'local'}

    def register():
        path.write_text(json.dumps({**policy, 'routes': routes}))

    def prompt(fields):
        return packet({**task, **fields})

    try:
        register()
        send(CREATE, creation, prompt(route), False)
        send(CREATE, creation, prompt(legacy), True, body='Fixture task and responsibility.')
        send(CREATE, creation, prompt(calendar), True, body='Fixture task and responsibility.')
        # The mock has received this request but returned no created ID.
        send(CREATE, creation, prompt(calendar), False)
        desktop.handoff_candidate = candidate
        send(CREATE, creation, prompt(picker), True, body='Fixture task and responsibility.')
        send(CREATE, creation, prompt(picker), False)

        # Use the independently recovered ID for Calendar. DateTimePicker's
        # positive create response identified the other chat.
        routes[:] = [{**old_address, **calendar, 'bindingState': 'active'},
                     {**picker_address, **picker, 'bindingState': 'active'},
                     {**old_address, **legacy}]
        register()
        send(TOOL, old_address, prompt(legacy), True, body='Fixture task and responsibility.')
        send(TOOL, old_address, prompt(route), False)
        send(TOOL, old_address, prompt(picker), False)
        send(TOOL, picker_address, prompt(calendar), False)
        send(TOOL, old_address, prompt(calendar), True, body='Fixture task and responsibility.')
        send(TOOL, picker_address, prompt(picker), True, body='Fixture task and responsibility.')
        send(TOOL, {'threadId': candidate}, prompt(picker), False)

        routes[1] = {**routes[1], **calendar, 'bindingState': 'pending'}
        register()
        send(TOOL, picker_address, prompt(calendar), False)
        routes[0]['bindingState'] = 'historical'
        routes[1]['bindingState'] = 'active'
        register()
        send(TOOL, old_address, prompt(calendar), False)
        send(TOOL, picker_address, prompt(calendar), True, body='Fixture task and responsibility.')

        routes.append({**creation, **route})
        routes.append({**creation, **calendar, 'createAttempt': 'calendar-conflict'})
        register()
        # A same-group legacy route may not silently accept a numbered packet.
        send(CREATE, creation, prompt(calendar), False)
        send(CREATE, creation, prompt(route), False)
    finally:
        desktop.handoff_candidate = None
        path.write_text(json.dumps(policy))

    print('PASS workItem: same-target routes, unknown create receipt, delivery body, binding history and legacy coexistence', flush=True)
