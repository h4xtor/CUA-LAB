import httpx
from fastapi.testclient import TestClient

def test_local_api_rejects_cross_origin_and_missing_token(tmp_path):
    from cua_lab.server import create_app
    with TestClient(create_app(tmp_path,token='test-auth')) as client:
        assert client.get('/api/health').status_code==200
        assert client.get('/api/status').status_code==401
        assert client.get('/api/status',headers={'X-Cua-Token':'test-auth'}).status_code==200
        assert client.post('/api/tasks',json={'objective':'test'},headers={'X-Cua-Token':'test-auth','Origin':'https://attacker.example'}).status_code==403
        assert client.get('/api/status',headers={'X-Cua-Token':'test-auth','Host':'attacker.example'}).status_code==403
        assert client.get('/').status_code==200

def test_local_provider_status_models_and_warmup(tmp_path):
    from cua_lab.local_provider import LocalVisionProvider
    from cua_lab.server import create_app
    calls=[]
    def respond(request):
        calls.append(request.url.path)
        if request.url.path.endswith('/models'):
            return httpx.Response(200,json={'data':[{'id':'qwen2.5vl:7b'}]})
        return httpx.Response(200,json={'model':'qwen2.5vl:7b','choices':[{'message':{'content':'ready'}}],'usage':{}})
    provider=LocalVisionProvider(tmp_path,httpx.AsyncClient(transport=httpx.MockTransport(respond)),model='qwen2.5vl:7b')
    headers={'X-Cua-Token':'test-auth'}
    with TestClient(create_app(tmp_path,token='test-auth',provider=provider)) as client:
        status=client.get('/api/status',headers=headers).json()
        assert status['provider']['local'] is True and status['provider']['kind']=='local'
        assert status['provider']['endpoint']=='http://127.0.0.1:11434/v1'
        listing=client.get('/api/models',headers=headers).json()
        assert listing['models']==['qwen2.5vl:7b'] and listing['selectable'] is True
        assert client.post('/api/models/select',json={'model':'not-installed'},headers=headers).status_code==409
        assert client.post('/api/models/select',json={'model':'qwen2.5vl:7b'},headers=headers).json()['model']=='qwen2.5vl:7b'
        warm=client.post('/api/warmup',headers=headers).json()
        assert warm['warmed'] is True and warm['model']=='qwen2.5vl:7b'
        probe=client.post('/api/vision-test',headers=headers).json()
        assert len(probe['expected'])==2 and probe['passed'] is False and probe['decision'] is False and probe['json'] is False
        assert '/v1/models' in calls and '/v1/chat/completions' in calls

def test_private_images_require_authentication(tmp_path):
    from cua_lab.server import create_app
    with TestClient(create_app(tmp_path,token='test-auth')) as client:
        assert client.get('/api/images/health/test.png').status_code==401
        assert client.get('/api/images/health/test.png',headers={'X-Cua-Token':'test-auth'}).status_code==404
