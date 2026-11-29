# -*- coding: utf-8 -*-
"""离线验证空响应、推理截断和安全暂停；不访问网络。"""
import json
import os
import sys
HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)
from core.deepseek import DeepSeek, AIEmptyResponse, AIUnavailable


def event(delta=None, finish=None):
    return ('data: ' + json.dumps({'choices': [{'delta': delta or {}, 'finish_reason': finish}]}) + '\n').encode()


EMPTY = [event({'reasoning_content': '推理片段，不是答案'}), event(finish='length'), b'data: [DONE]\n']
ANSWER = [event({'content': '{"letters":["A"],"confidence":0.9}'}), event(finish='stop'), b'data: [DONE]\n']


class Response:
    def __init__(self, lines): self.lines = lines
    def __iter__(self): return iter(self.lines)
    def close(self): pass


class Opener:
    def __init__(self, scripts): self.scripts, self.calls = list(scripts), []
    def open(self, request, timeout=None):
        self.calls.append(json.loads(request.data.decode('utf-8')))
        return Response(self.scripts.pop(0))


def main():
    messages = [{'role': 'user', 'content': '测试'}]
    ai = DeepSeek({'api_key':'test', 'model':'deepseek-flash', 'retries':1})
    ai.opener = Opener([EMPTY, ANSWER])
    status = []
    result = ai.stream_chat(messages, on_status=status.append)
    assert json.loads(result)['letters'] == ['A']
    assert 'thinking' not in ai.opener.calls[0]
    assert ai.opener.calls[1]['thinking'] == {'type':'disabled'}
    assert len(ai.opener.calls) == 2 and status
    print('AI EMPTY RESPONSE FALLBACK PASS')

    ai.opener = Opener([EMPTY, EMPTY])
    try:
        ai.stream_chat(messages)
    except AIEmptyResponse as e:
        assert '仅收到思考内容' in str(e) and '输出长度上限' in str(e)
        print('AI STILL EMPTY RAISES PASS')
    else:
        raise AssertionError('空响应不得伪造答案')

    ai.opener = Opener([ANSWER])
    assert json.loads(ai.stream_chat(messages))['letters'] == ['A']
    assert len(ai.opener.calls) == 1 and 'thinking' not in ai.opener.calls[0]
    print('AI NORMAL RESPONSE PASS')

    ai.opener = Opener([ANSWER])
    calls = [0]
    def cancelled():
        calls[0] += 1
        return calls[0] >= 3
    try:
        ai.stream_chat(messages, cancel=cancelled)
    except AIUnavailable:
        print('AI CANCEL DOES NOT RETURN PARTIAL ANSWER PASS')
    else:
        raise AssertionError('取消后不得返回部分答案')


if __name__ == '__main__': main()
