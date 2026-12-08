"""Runtime model contract. Model output never becomes a shell command."""
import copy
import json
from typing import Literal
import jsonschema
from pydantic import BaseModel, ConfigDict, Field, model_validator

READ_TOOLS = frozenset({'list_windows', 'list_apps', 'get_window_state', 'get_desktop_state'})
ALLOWED_FIELDS = {
    'list_windows': {'pid', 'on_screen_only'}, 'list_apps': set(),
    'get_window_state': {'pid', 'window_id', 'max_depth', 'max_elements', 'query'},
    'get_desktop_state': set(),
    'click': {'target', 'pid', 'window_id', 'element_token', 'x', 'y', 'button', 'count', 'delivery_mode'},
    'hotkey': {'target', 'pid', 'window_id', 'keys', 'delivery_mode'},
    'press_key': {'target', 'pid', 'window_id', 'key', 'modifiers', 'delivery_mode'},
    'type_text': {'target', 'pid', 'window_id', 'text', 'element_token', 'delivery_mode'},
    'scroll': {'target', 'pid', 'window_id', 'x', 'y', 'direction', 'amount', 'by', 'delivery_mode'},
    'bring_to_front': {'pid', 'window_id'},
    'launch_app': {'name'},
}

class Action(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    tool: str
    arguments: dict

class Decision(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    status: Literal['continue', 'completed', 'needs_approval', 'blocked', 'failed']
    observation: str = Field(max_length=1600)
    user_message: str = Field(max_length=1600)
    action: Action | None
    expected_result: str = Field(max_length=1000)
    requires_approval: bool
    evidence: str = Field(max_length=1600)

    @model_validator(mode='after')
    def consistent(self):
        if self.status in ('continue', 'needs_approval') and self.action is None:
            raise ValueError('An executable state needs an action')
        if self.status in ('completed', 'blocked', 'failed') and self.action is not None:
            raise ValueError('Terminal states cannot contain actions')
        if self.status == 'completed' and not self.evidence.strip():
            raise ValueError('Completion requires observable evidence')
        return self

class Verification(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    satisfied: bool
    evidence: str = Field(min_length=1, max_length=1600)

# Local vision models phrase the same contract in many ways. These coercions
# accept the common spellings while tool names and arguments remain strictly
# validated by validate_action() and the live driver schema.
STATUS_ALIASES = {
    'done': 'completed', 'finish': 'completed', 'finished': 'completed', 'complete': 'completed',
    'success': 'completed', 'succeeded': 'completed', 'ok': 'completed',
    'next': 'continue', 'step': 'continue', 'act': 'continue', 'action': 'continue', 'running': 'continue',
    'approval': 'needs_approval', 'need_approval': 'needs_approval', 'approve': 'needs_approval',
    'error': 'failed', 'failure': 'failed', 'fail': 'failed',
    'stop': 'blocked', 'stuck': 'blocked', 'cannot': 'blocked',
}

def _text(data, key, limit=1600):
    value = data.get(key)
    return value[:limit] if isinstance(value, str) else ''

def coerce_decision(payload):
    """Normalise a local model's JSON into the Decision contract.

    Only shapes are relaxed: unknown top-level keys are dropped and common
    aliases resolved, but the action still has to pass validate_action().
    """
    if not isinstance(payload, dict):
        raise ValueError('Model output is not a JSON object')
    data = dict(payload)
    for wrapper in ('decision', 'result', 'response', 'output', 'final'):
        inner = data.pop(wrapper, None)
        if isinstance(inner, dict) and ('status' in inner or 'action' in inner):
            data = {**inner, **data}
            break
    status = str(data.get('status', '')).strip().lower().replace('-', '_').replace(' ', '_')
    data['status'] = STATUS_ALIASES.get(status, status)
    action = data.get('action')
    if isinstance(action, str):
        try:
            action = json.loads(action)
        except ValueError:
            action = None
    if isinstance(action, dict):
        if 'tool' not in action:
            for name in ('name', 'tool_name', 'action'):
                if isinstance(action.get(name), str):
                    action = {'tool': action[name], 'arguments': action.get('arguments', action.get('parameters', action.get('args')))}
                    break
        arguments = action.get('arguments', action.get('parameters', action.get('args')))
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                arguments = None
        if arguments is None:
            arguments = {}
        data['action'] = {'tool': str(action.get('tool', '')).strip(), 'arguments': arguments}
    elif action is None:
        data['action'] = None
    data = {k: v for k, v in data.items() if k in Decision.model_fields}
    for key in ('observation', 'user_message', 'expected_result', 'evidence'):
        data[key] = _text(data, key)
    if not isinstance(data.get('requires_approval'), bool):
        data['requires_approval'] = data.get('status') == 'needs_approval'
    return Decision.model_validate(data)

def coerce_verification(payload):
    """Normalise a local model's verification JSON; missing evidence fails closed."""
    if not isinstance(payload, dict):
        raise ValueError('Model output is not a JSON object')
    satisfied = payload.get('satisfied', payload.get('verified', payload.get('success', payload.get('complete'))))
    if isinstance(satisfied, str):
        satisfied = satisfied.strip().lower() in ('true', 'yes', '1', 'satisfied', 'verified', 'complete')
    evidence = payload.get('evidence', payload.get('proof', payload.get('observed', payload.get('reason', ''))))
    if not isinstance(evidence, str) or not evidence.strip():
        return Verification(satisfied=False, evidence='No evidence reported')
    return Verification(satisfied=bool(satisfied), evidence=evidence.strip()[:1600])

def public_schemas(tools):
    result = {}
    for tool in tools:
        name = tool['name']
        if name not in ALLOWED_FIELDS:
            continue
        schema = copy.deepcopy(tool['inputSchema'])
        schema['properties'] = {k: v for k, v in schema.get('properties', {}).items() if k in ALLOWED_FIELDS[name]}
        schema['additionalProperties'] = False
        # If a driver version requires an unsupported field, disable that tool.
        if not set(schema.get('required', [])) <= set(schema['properties']):
            continue
        if name == 'launch_app':
            schema = {'type': 'object', 'properties': {'name': {'enum': ['Calculator', 'Chrome', 'Microsoft Edge']}}, 'required': ['name'], 'additionalProperties': False}
        result[name] = schema
    return result

def validate_action(action, schemas):
    parsed = Action.model_validate(action)
    if parsed.tool not in ALLOWED_FIELDS or parsed.tool not in schemas:
        raise ValueError('Unknown or unavailable tool')
    if not set(parsed.arguments) <= ALLOWED_FIELDS[parsed.tool]:
        raise ValueError('Unsupported argument')
    try:
        jsonschema.Draft202012Validator(schemas[parsed.tool]).validate(parsed.arguments)
    except jsonschema.ValidationError as exc:
        raise ValueError('Invalid tool argument shape') from exc
    a = parsed.arguments
    if 'text' in a and (not isinstance(a['text'], str) or len(a['text']) > 4000):
        raise ValueError('Text exceeds 4000 characters')
    if 'max_elements' in a and not 1 <= a['max_elements'] <= 150:
        raise ValueError('max_elements must be 1..150')
    if 'max_depth' in a and not 1 <= a['max_depth'] <= 12:
        raise ValueError('max_depth must be 1..12')
    if 'target' in a:
        target = a['target']
        expected = {'kind', 'pid', 'window_id'} if target.get('kind') == 'window' else {'kind', 'display_id'}
        if set(target) != expected or target.get('kind') not in ('window', 'desktop'):
            raise ValueError('Invalid exact target')
        if target.get('kind') == 'desktop' and target['display_id'] != 'primary':
            raise ValueError('Driver desktop input supports primary display only; use a window target')
    return parsed.model_dump()
