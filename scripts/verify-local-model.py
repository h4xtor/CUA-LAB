#!/usr/bin/env python3
"""Verify a local vision model against CUA LAB's contract without a desktop.

Usage:
    python scripts/verify-local-model.py
    python scripts/verify-local-model.py --base-url http://127.0.0.1:1234 --model qwen2.5vl:7b

Checks, in order: the server answers /v1/models; the model reads generated
digits and returns a valid decision object; it plans a valid action from a
synthetic observation with a screenshot attached; it returns a verification
object. Exit code 0 means every check passed. This does not test the Windows
driver or any real window.
"""
import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cua_lab import vision
from cua_lab.local_provider import LocalVisionProvider
from cua_lab.protocol import validate_action
from cua_lab.runtime import fill_target

TARGET = {'type': 'object', 'properties': {'kind': {'type': 'string'}, 'pid': {'type': 'integer'}, 'window_id': {'type': 'integer'}},
          'required': ['kind', 'pid', 'window_id']}
SCHEMAS = {
    'list_windows': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    'get_window_state': {'type': 'object', 'properties': {'pid': {'type': 'integer'}, 'window_id': {'type': 'integer'}},
                         'required': ['pid', 'window_id']},
    'launch_app': {'type': 'object', 'properties': {'name': {'type': 'string'}}, 'required': ['name']},
    'click': {'type': 'object', 'properties': {'target': TARGET, 'element_token': {'type': 'string'},
                                               'x': {'type': 'integer'}, 'y': {'type': 'integer'}},
              'required': ['target'], 'additionalProperties': False},
    'press_key': {'type': 'object', 'properties': {'target': TARGET, 'key': {'type': 'string'}},
                  'required': ['target', 'key'], 'additionalProperties': False},
    'type_text': {'type': 'object', 'properties': {'target': TARGET, 'text': {'type': 'string'}},
                  'required': ['target', 'text'], 'additionalProperties': False},
}
OBSERVATION = {
    'window': {'pid': 4242, 'window_id': 99, 'app_name': 'Image Viewer', 'window_title': 'digits.png', 'elements': []},
    'windows': [{'pid': 4242, 'window_id': 99, 'window_title': 'digits.png'}],
    'screenshot': 'probe/screenshots/digits.png',
}
CONTEXT = {'objective': 'Click the digit 7 in the image.', 'read_only': False,
           'observation': OBSERVATION, 'recent_actions': [], 'knowledge': []}


async def run(args):
    root = Path(tempfile.mkdtemp(prefix='cua-local-probe-'))
    provider = LocalVisionProvider(root, base_url=args.base_url, model=args.model or None)
    failures = 0

    def report(ok, label, detail=''):
        nonlocal failures
        failures += 0 if ok else 1
        print(('PASS ' if ok else 'FAIL ') + label + (': ' + detail if detail else ''))

    try:
        health = await provider.health()
        report(health['connected'], 'server', health['detail'])
        if not health['connected']:
            return failures
        print('models:', ', '.join(health['models']) or '(none)')
        probe = await provider.vision_test()
        report(probe['passed'], 'vision + decision contract',
               '%s (expected %s, answer %s, %s ms)' % (probe['detail'], probe['expected'], probe['answer'], probe['ms']))
        folder = root / 'sessions' / 'probe' / 'screenshots'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'digits.png').write_bytes(vision.digit_png(7, 3))
        decision, _ = await provider.decide(CONTEXT, SCHEMAS, image='probe/screenshots/digits.png')
        print('plan:', decision.status, '|', decision.action.tool if decision.action else 'no action', '|', decision.user_message)
        if not decision.action:
            report(False, 'action validation', 'the model did not plan an action for the sample task')
        else:
            action = fill_target(decision.action.model_dump(), SCHEMAS, OBSERVATION)
            action_ok = True
            try:
                validate_action(action, SCHEMAS)
            except ValueError:
                action_ok = False
            target = action.get('arguments', {}).get('target') or {}
            if action_ok and target.get('kind') == 'window':
                window = OBSERVATION['window']
                action_ok = target.get('pid') == window['pid'] and target.get('window_id') == window['window_id']
            report(action_ok, 'action validation', json.dumps(action))
        verification, _ = await provider.verify(
            {'objective': 'Describe the image', 'expected_result': 'The attached image shows the digits 73',
             'observation': OBSERVATION},
            image='probe/screenshots/digits.png',
        )
        report(verification.satisfied, 'verification', verification.evidence)
    except Exception as exc:
        failures += 1
        print('FAIL error: %s: %s' % (type(exc).__name__, exc))
    finally:
        await provider.close()
    return failures


def main():
    parser = argparse.ArgumentParser(description='Check a local vision model against the CUA LAB contract.')
    parser.add_argument('--base-url', default=None, help='OpenAI-compatible /v1 endpoint (default: CUA_LAB_BASE_URL or Ollama)')
    parser.add_argument('--model', default=None, help='Model id (default: CUA_LAB_MODEL or auto-detect)')
    args = parser.parse_args()
    failures = asyncio.run(run(args))
    print('\nRESULT:', 'PASS' if failures == 0 else 'FAIL')
    return 0 if failures == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
