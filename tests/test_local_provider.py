import json
import httpx
import pytest
from cua_lab import vision
from cua_lab.local_provider import LocalVisionProvider, extract_json, normalize_base
from cua_lab.protocol import coerce_decision, coerce_verification
from cua_lab.provider import OpenRouterProvider
from cua_lab.providers import create_provider

DECISION = {
    'status': 'continue',
    'observation': 'Calculator is open',
    'user_message': 'Press 7',
    'action': {'tool': 'press_key', 'arguments': {'key': '7'}},
    'expected_result': '7 appears on the display',
    'requires_approval': False,
    'evidence': '',
}


class Server:
    def __init__(self, replies=None, models=None):
        self.replies = list(replies or [])
        self.models = models if models is not None else [{'id': 'llama3.2:3b'}, {'id': 'qwen2.5vl:7b'}]
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path.endswith('/models'):
            return httpx.Response(200, json={'data': self.models})
        return self.replies.pop(0)


def completion(content, model='qwen2.5vl:7b', prompt=120, generated=30):
    return httpx.Response(200, json={
        'model': model,
        'choices': [{'message': {'role': 'assistant', 'content': content}}],
        'usage': {'prompt_tokens': prompt, 'completion_tokens': generated},
    })


def screenshot(root, width=8, height=8):
    folder = root / 'sessions' / 's' / 'screenshots'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'shot.png').write_bytes(vision._encode_png(width, height, 4, bytes([40, 80, 120, 255]) * (width * height)))
    return 's/screenshots/shot.png'


def provider(root, server, **kwargs):
    return LocalVisionProvider(root, httpx.AsyncClient(transport=httpx.MockTransport(server)),
                               base_url='http://127.0.0.1:11434', model='qwen2.5vl:7b', **kwargs)


def context():
    return {
        'objective': 'press 7 on the calculator',
        'read_only': False,
        'observation': {
            'window': {'pid': 1, 'window_id': 2, 'app_name': 'Calculator', 'window_title': 'Calculator',
                       'elements': [{'element_token': 's1:1', 'role': 'button', 'label': '7'}]},
            'windows': [], 'screenshot': 's/screenshots/shot.png',
        },
        'recent_actions': [], 'knowledge': [],
    }


def test_base_url_normalisation():
    assert normalize_base('127.0.0.1:1234') == 'http://127.0.0.1:1234/v1'
    assert normalize_base('http://localhost:8080/v1/') == 'http://localhost:8080/v1'
    assert normalize_base('http://127.0.0.1:11434/v1/chat/completions') == 'http://127.0.0.1:11434/v1'
    assert normalize_base('http://127.0.0.1:8080/chat/completions') == 'http://127.0.0.1:8080/v1'
    assert normalize_base('') == 'http://127.0.0.1:11434/v1'
    with pytest.raises(ValueError):
        normalize_base('ftp://example.test')
    with pytest.raises(ValueError):
        normalize_base('http://user:secret@127.0.0.1:11434/v1')


def test_json_extraction_tolerates_fences_and_prose():
    assert extract_json('```json\n{"status":"continue"}\n```') == {'status': 'continue'}
    assert extract_json('Sure, here it is: {"a": {"b": "{not json}"}} — done') == {'a': {'b': '{not json}'}}
    with pytest.raises(ValueError):
        extract_json('no object here')


def test_decision_coercion_accepts_local_model_spellings():
    decision = coerce_decision({'status': 'done', 'observation': 'x', 'action': None,
                                'evidence': '437', 'extra_key': 'dropped'})
    assert decision.status == 'completed' and decision.evidence == '437'
    decision = coerce_decision({'result': {'status': 'next', 'action': {'name': 'click', 'parameters': '{"element_token":"s1:1"}'}}})
    assert decision.status == 'continue' and decision.action.arguments == {'element_token': 's1:1'}
    assert decision.requires_approval is False
    verification = coerce_verification({'verified': 'yes', 'proof': '437'})
    assert verification.satisfied and verification.evidence == '437'
    assert coerce_verification({'satisfied': True}).satisfied is False


async def test_decide_sends_screenshot_compactly_and_reports_scale(tmp_path, monkeypatch):
    monkeypatch.setenv('CUA_LAB_IMAGE_MAX_WIDTH', '4')
    monkeypatch.delenv('CUA_LAB_LOCAL_API_KEY', raising=False)
    server = Server([completion('```json\n' + json.dumps(DECISION) + '\n```')])
    model = provider(tmp_path, server)
    path = screenshot(tmp_path)
    decision, metric = await model.decide(context(), {'press_key': {
        'type': 'object',
        'properties': {'key': {'type': 'string'}, 'target': {'type': 'object'}},
        'required': ['key', 'target'],
    }}, image=path)
    assert decision.status == 'continue' and decision.action.tool == 'press_key'
    assert metric['image_scale'] == 0.5 and metric['image_width'] == 4 and metric['local'] is True
    body = json.loads(server.requests[-1].content)
    assert body['model'] == 'qwen2.5vl:7b' and body['temperature'] == 0
    assert body['response_format'] == {'type': 'json_object'}
    assert 'Authorization' not in server.requests[-1].headers
    system, user = body['messages']
    assert 'computer-use' in system['content']
    text = user['content'][0]['text']
    assert 'press 7 on the calculator' in text and '[s1:1] button "7"' in text
    assert 'press_key(key*' in text
    image = user['content'][1]
    assert image['type'] == 'image_url' and image['image_url']['url'].startswith('data:image/png;base64,')
    await model.close()


async def test_invalid_json_is_repaired_once(tmp_path):
    server = Server([completion('I will press 7 now.'), completion(json.dumps(DECISION))])
    model = provider(tmp_path, server)
    decision, metric = await model.decide(context(), {'press_key': {'type': 'object', 'properties': {'key': {'type': 'string'}}}})
    assert decision.status == 'continue' and decision.action.tool == 'press_key'
    assert len(server.requests) == 2 and metric['retries'] == 1
    repair = json.loads(server.requests[-1].content)['messages']
    assert repair[-1]['role'] == 'user' and 'not usable' in repair[-1]['content']
    await model.close()


async def test_unsupported_json_mode_falls_back_to_prompt_only(tmp_path):
    server = Server([httpx.Response(400), completion(json.dumps(DECISION))])
    model = provider(tmp_path, server)
    decision, _ = await model.decide(context(), {'press_key': {'type': 'object', 'properties': {'key': {'type': 'string'}}}})
    assert decision.status == 'continue'
    assert 'response_format' not in json.loads(server.requests[-1].content)
    await model.close()


async def test_auth_header_is_used_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv('CUA_LAB_LOCAL_API_KEY', 'local-test-key')
    server = Server([completion(json.dumps(DECISION))])
    model = provider(tmp_path, server)
    await model.decide(context(), {'press_key': {'type': 'object', 'properties': {'key': {'type': 'string'}}}})
    assert server.requests[-1].headers['Authorization'] == 'Bearer local-test-key'
    await model.close()


async def test_health_reports_missing_key_and_auto_selects_vision_model(tmp_path, monkeypatch):
    monkeypatch.delenv('CUA_LAB_LOCAL_API_KEY', raising=False)
    transport = httpx.MockTransport(lambda request: httpx.Response(401))
    model = LocalVisionProvider(tmp_path, httpx.AsyncClient(transport=transport), model='')
    status = await model.health()
    assert status['connected'] is False and 'CUA_LAB_LOCAL_API_KEY' in status['detail']
    await model.close()

    server = Server([completion(json.dumps(DECISION))])
    model = LocalVisionProvider(tmp_path, httpx.AsyncClient(transport=httpx.MockTransport(server)), model='')
    await model.decide(context(), {'press_key': {'type': 'object', 'properties': {'key': {'type': 'string'}}}})
    assert model.model == 'qwen2.5vl:7b'
    await model.close()


async def test_model_selection_is_limited_to_installed_models(tmp_path):
    server = Server()
    model = provider(tmp_path, server)
    assert (await model.select_model('llama3.2:3b'))['vision'] is False
    with pytest.raises(ValueError):
        await model.select_model('../../etc/passwd')
    await model.close()


def probe_reply(evidence):
    return completion(json.dumps({'status': 'blocked', 'observation': evidence, 'user_message': 'vision probe',
                                  'action': None, 'expected_result': '', 'requires_approval': False, 'evidence': evidence}))

async def test_element_budget_caps_prompt_for_small_context_models(tmp_path, monkeypatch):
    monkeypatch.setenv('CUA_LAB_ELEMENT_CHARS', '500')
    server = Server([completion(json.dumps(DECISION))])
    model = provider(tmp_path, server)
    ctx = context()
    ctx['observation']['window']['elements'] = [
        {'element_token': 's1:%d' % index, 'role': 'button', 'label': 'label-%d' % index} for index in range(30)]
    await model.decide(ctx, {'press_key': {'type': 'object', 'properties': {'key': {'type': 'string'}}}})
    body = json.loads(server.requests[-1].content)
    text = body['messages'][1]['content']
    assert isinstance(text, str) and 0 < text.count('label-') <= 21
    await model.close()

async def test_vision_probe_checks_image_and_decision_contract(tmp_path):
    server = Server([probe_reply('73')])
    model = provider(tmp_path, server)
    result = await model.vision_test(digits=[7, 3])
    assert result['passed'] is True and result['expected'] == '73' and result['decision'] is True
    body = json.loads(server.requests[-1].content)
    image = body['messages'][-1]['content'][1]
    assert image['type'] == 'image_url' and image['image_url']['url'].startswith('data:image/png;base64,')
    assert 'computer-use agent' in body['messages'][0]['content']
    await model.close()

async def test_vision_probe_reports_a_misread_digit(tmp_path):
    server = Server([probe_reply('13')])
    model = provider(tmp_path, server)
    result = await model.vision_test(digits=[7, 3])
    assert result['passed'] is False and result['answer'] == '13' and result['decision'] is True
    await model.close()

async def test_vision_probe_rejects_json_that_is_not_the_decision_contract(tmp_path):
    server = Server([completion('{"digit": 7}')])
    model = provider(tmp_path, server)
    result = await model.vision_test(digits=[7, 3])
    assert result['passed'] is False and result['decision'] is False and result['json'] is True
    await model.close()

async def test_verify_parses_local_verification(tmp_path):
    server = Server([completion('{"verified": "yes", "proof": "437"}')])
    model = provider(tmp_path, server)
    result, metric = await model.verify({'expected_result': '437', 'observation': context()['observation']})
    assert result.satisfied and result.evidence == '437' and metric['input_tokens'] == 120
    await model.close()


def test_provider_factory_prefers_explicit_configuration(monkeypatch, tmp_path):
    monkeypatch.delenv('CUA_LAB_PROVIDER', raising=False)
    monkeypatch.delenv('CUA_LAB_BASE_URL', raising=False)
    monkeypatch.setenv('OPENROUTER_API_KEY', 'test-only')
    assert isinstance(create_provider(tmp_path), OpenRouterProvider)
    monkeypatch.setenv('CUA_LAB_BASE_URL', 'http://127.0.0.1:1234')
    assert isinstance(create_provider(tmp_path), LocalVisionProvider)
    monkeypatch.setenv('CUA_LAB_PROVIDER', 'openrouter')
    assert isinstance(create_provider(tmp_path), OpenRouterProvider)
    monkeypatch.setenv('CUA_LAB_PROVIDER', 'nonsense')
    with pytest.raises(ValueError):
        create_provider(tmp_path)
    monkeypatch.setenv('CUA_LAB_PROVIDER', 'local')
    monkeypatch.delenv('CUA_LAB_BASE_URL')
    assert isinstance(create_provider(tmp_path), LocalVisionProvider)
