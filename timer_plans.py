"""Named weekly plans and a separate automatic plan. No hardware access."""
import copy
import json
import os
import re
import tempfile
import uuid
from pathlib import Path

DAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
MAX_PLANS = 5


def empty_schedule():
    return {day: [False] * 24 for day in DAYS}


def checked_schedule(schedule):
    if not isinstance(schedule, dict) or set(schedule) != set(DAYS):
        raise ValueError('A plan must contain all seven weekdays')
    if any(not isinstance(v, list) or len(v) != 24 or any(type(x) is not bool for x in v)
           for v in schedule.values()):
        raise ValueError('A plan must contain 24 boolean hours per day')
    return copy.deepcopy(schedule)


def checked_name(name):
    if not isinstance(name, str) or any(ord(c) < 32 for c in name):
        raise ValueError('Invalid plan name')
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise ValueError('Plan names must contain 1 to 60 characters')
    return name


def normalize_plans(settings):
    result = copy.deepcopy(settings)
    legacy = checked_schedule(result['schedule'])
    if 'plans' not in result:
        result.update(plan_version=1, plans=[{'id': 'default', 'name': 'Min tidsplan', 'schedule': legacy}],
                      selected_plan_id='default', auto_schedule=copy.deepcopy(legacy))
    if type(result.get('plan_version')) is not int or result['plan_version'] != 1:
        raise ValueError('Unsupported plan format')
    plans = result['plans']
    if not isinstance(plans, list) or len(plans) > MAX_PLANS:
        raise ValueError('At most five plans can be saved')
    ids, names = set(), set()
    for plan in plans:
        if (not isinstance(plan, dict) or not isinstance(plan.get('id'), str)
                or plan['id'] == 'auto' or not re.fullmatch(r'[a-zA-Z0-9_-]{1,40}', plan['id'])):
            raise ValueError('Invalid plan identifier')
        plan['name'] = checked_name(plan.get('name'))
        if plan['id'] in ids or plan['name'].casefold() in names:
            raise ValueError('Plan identifiers and names must be unique')
        ids.add(plan['id']); names.add(plan['name'].casefold())
        plan['schedule'] = checked_schedule(plan.get('schedule'))
    selected = result.get('selected_plan_id')
    if selected is not None and selected not in ids:
        raise ValueError('Selected plan does not exist')
    result['auto_schedule'] = checked_schedule(result.get('auto_schedule'))
    if result.get('auto_timer_enabled') and result.get('auto_timer_mode') == 'history':
        result['schedule'] = copy.deepcopy(result['auto_schedule'])
    else:
        selected_plan = next((p for p in plans if p['id'] == selected), None)
        result['schedule'] = copy.deepcopy(selected_plan['schedule']) if selected_plan else empty_schedule()
    return result


def change_plan(settings, operation, plan_id=None, name=None, copy_from=None):
    result = normalize_plans(settings)
    plans = result['plans']
    plan = next((p for p in plans if p['id'] == plan_id), None)
    if operation == 'create':
        if len(plans) >= MAX_PLANS:
            raise ValueError('At most five plans can be saved')
        source = empty_schedule()
        if copy_from == 'auto':
            source = result['auto_schedule']
        elif copy_from is not None:
            origin = next((p for p in plans if p['id'] == copy_from), None)
            if origin is None:
                raise KeyError('Source plan not found')
            source = origin['schedule']
        plans.append({'id': uuid.uuid4().hex, 'name': checked_name(name), 'schedule': copy.deepcopy(source)})
    else:
        if plan is None:
            raise KeyError('Plan not found')
        if operation == 'rename':
            plan['name'] = checked_name(name)
        elif operation == 'delete':
            if (plan_id == result['selected_plan_id'] and result.get('enabled')
                    and not result.get('auto_timer_enabled')):
                raise ValueError('Select another plan or disable Advanced Timer before deleting the active plan')
            plans.remove(plan)
            if result['selected_plan_id'] == plan_id:
                result['selected_plan_id'] = None
        elif operation == 'select':
            result.update(selected_plan_id=plan_id, auto_timer_enabled=False, enabled=True)
        else:
            raise ValueError('Invalid plan operation')
    result.update(last_slot=None, last_action=None)
    return normalize_plans(result)


def edit_plan(settings, plan_id, day=None, hour=None, enabled=None, reset=None):
    result = normalize_plans(settings)
    target = next((p for p in result['plans'] if p['id'] == plan_id), None)
    if target is None:
        raise KeyError('Plan not found')
    if reset is not None:
        if type(reset) is not bool:
            raise ValueError('Invalid reset state')
        target['schedule'] = {d: [reset] * 24 for d in DAYS}
    else:
        if day not in DAYS or type(hour) is not int or not 0 <= hour <= 23 or type(enabled) is not bool:
            raise ValueError('Invalid plan hour')
        target['schedule'][day][hour] = enabled
    result.update(last_slot=None)
    return normalize_plans(result)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush(); os.fsync(handle.fileno())
        os.replace(temporary, path)
        if hasattr(os, 'O_DIRECTORY'):
            descriptor = os.open(path.parent, os.O_DIRECTORY)
            try: os.fsync(descriptor)
            finally: os.close(descriptor)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)
