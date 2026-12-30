import json
from unittest.mock import patch
import pytest
import requests
from resolver import (Target, ResolveError, normalize_input, parse_page, resolve,
                      extract_room)

def room(status=2):
    return {'status': status, 'id_str': '10001', 'title': '测试直播',
            'owner': {'nickname': '测试主播', 'status': 1},
            'stream_url': {'flv_pull_url': {'HD1': 'https://example.test/live.flv?a=1&b=2'}}}

def page(data, split=False, text_record=False):
    record = 'd:' + json.dumps(['$', 'node', None, {'state': {'roomStore': {'roomInfo': {'room':data}}}}])
    if split:
        chunks = [record[:80], record[80:]]
    else:
        chunks = [record]
    if text_record:
        chunks.insert(0, 'f:T5,hello')
    return ''.join('<script>self.__pace_f.push(' + json.dumps([1, part]) + ')</script>' for part in chunks)

@pytest.mark.parametrize('value', ['402393295159',' 402393295159 ',
    'https://live.douyin.com/402393295159',
    'https://live.douyin.com/402393295159/?enter_from=share',
    '复制链接 https://live.douyin.com/402393295159 到浏览器'])
def test_room_input(value):
    assert normalize_input(value) == Target('room','402393295159')

@pytest.mark.parametrize('value', ['', '  ', 'abc', 'https://evil.test/123',
    'https://live.douyin.com.evil.test/123', 'file:///C:/test', '1'*25])
def test_invalid_room_input(value):
    with pytest.raises(ResolveError):
        normalize_input(value)

@pytest.mark.parametrize('url', ['https://example.test/live.flv?stream=abc',
    'rtmp://example.test/live/stream', 'rtsp://example.test/live', 'http://127.0.0.1:8765/video'])
def test_direct_stream(url):
    assert normalize_input(url, True) == Target('stream', url)

@pytest.mark.parametrize('url', ['file:///C:/test', 'https://user:pass@example.test/x',
    'https://example.test/x' + chr(10) + 'header: x', 'https://[invalid'])
def test_reject_bad_direct_stream(url):
    with pytest.raises(ResolveError):
        normalize_input(url, True)

@pytest.mark.parametrize('split,text_record', [(False,False),(True,False),(False,True)])
def test_page_schema_and_flight_chunks(split,text_record):
    result = parse_page(page(room(),split,text_record),'10001')
    assert result.author == '测试主播'
    assert result.title == '测试直播'
    assert result.stream_url.startswith('https://example.test/')

def test_render_data_script():
    text = '<script id="RENDER_DATA">' + json.dumps({'room':room()}) + '</script>'
    assert parse_page(text,'10001').room_id == '10001'

def test_offline_not_confused_with_schema_error():
    with pytest.raises(ResolveError) as result:
        parse_page(page(room(4)),'10001')
    assert result.value.code == 'offline'
    with pytest.raises(ResolveError) as result:
        parse_page('<html>new incompatible page</html>','10001')
    assert result.value.code == 'schema'

def test_missing_nonessential_metadata():
    data = room()
    del data['title'], data['owner']
    assert parse_page(page(data),'1').stream_url

def test_ignore_audio_only_stream():
    data = room()
    data['stream_url']['flv_pull_url']['HD1'] = 'https://example.test/live.flv?only_audio=1'
    data['stream_url']['flv_pull_url']['SD2'] = 'https://example.test/video.flv'
    assert parse_page(page(data),'1').quality == 'SD2'

def test_sdk_stream_data():
    data = room()
    data['stream_url'] = {'live_core_sdk_data': {'pull_data': {'stream_data': json.dumps(
        {'data': {'hd': {'main': {'flv':'https://example.test/sdk.flv'}}}})}}}
    assert parse_page(page(data),'1').quality == 'hd'

def test_timeout_message():
    with patch('requests.Session.get', side_effect=requests.exceptions.Timeout):
        with pytest.raises(ResolveError) as error:
            resolve(Target('room', '1'))
    assert error.value.code == 'network'

def test_direct_stream_needs_no_room_request():
    with patch('requests.Session.get', side_effect=AssertionError('unexpected request')):
        assert resolve(Target('stream','https://example.test/a.flv')).room_id == ''
