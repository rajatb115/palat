# SPDX-License-Identifier: MIT
import json
import os
import subprocess
import sys
import time

from flipsql import runner

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _records(path):
    return [json.loads(line) for line in open(path)]


def _task(t):
    if t == 'slow':
        time.sleep(30)
    if t == 'die':
        os._exit(3)
    if t == 'raise':
        raise ValueError('boom')
    return {'status': 'ok', 'value': t}


def _parts(t):
    yield {'first': 1}
    if t == 'slow':
        time.sleep(30)
    yield {'second': 2}


def _run(tasks, fn, out, **kw):
    kw.setdefault('workers', 4)
    kw.setdefault('timeout', 2)
    return runner.run(tasks, fn, str(out), key=lambda t: t, record_key=lambda r: r['task'],
                      decorate=lambda t, r: r.update(task=t), progress=0, **kw)


def test_parse_only_and_shard(tmp_path):
    assert runner.parse_only(None) is None
    assert runner.parse_only('') == []
    assert runner.parse_only('3,1,2') == [3, 1, 2]
    f = tmp_path / 'lines.txt'
    f.write_text('4,5\n6')
    assert runner.parse_only(f'@{f}') == [4, 5, 6]
    items = list(range(10))
    assert runner.shard(items, None) == items
    parts = [runner.shard(items, f'{k}/3') for k in (1, 2, 3)]
    assert parts == [[0, 3, 6, 9], [1, 4, 7], [2, 5, 8]]
    assert sorted(x for p in parts for x in p) == items


def test_timeout_crash_and_exception(tmp_path):
    out = tmp_path / 'out.jsonl'
    n = _run(['a', 'slow', 'die', 'raise', 'b'], _task, out)
    assert n == 5
    recs = {r['task']: r for r in _records(out)}
    assert recs['a'] == {'status': 'ok', 'value': 'a', 'task': 'a'}
    assert recs['slow']['status'] == 'timeout'
    assert recs['die']['status'] == 'crash'
    assert recs['raise']['status'] == 'crash' and 'ValueError: boom' in recs['raise']['error']


def test_generator_keeps_parts_on_timeout(tmp_path):
    out = tmp_path / 'out.jsonl'
    _run(['fast', 'slow'], _parts, out, on_timeout=lambda t, r: {**r, 'error': 'outer timeout'})
    recs = {r['task']: r for r in _records(out)}
    assert recs['fast'] == {'first': 1, 'second': 2, 'task': 'fast'}
    assert recs['slow'] == {'first': 1, 'error': 'outer timeout', 'task': 'slow'}


def test_shards_and_resume_cover_every_task_once(tmp_path):
    tasks = [f't{i}' for i in range(11)]
    parts = []
    for k in (1, 2, 3):
        parts.append(tmp_path / f'part{k}.jsonl')
        _run(tasks, _task, parts[-1], shard_spec=f'{k}/3')
    # resume a part after losing its last record: only that task runs again
    lines = parts[0].read_text().splitlines()
    parts[0].write_text('\n'.join(lines[:-1]) + '\n')
    assert _run(tasks, _task, parts[0], shard_spec='1/3', resume=True) == 1
    merged = tmp_path / 'all.jsonl'
    subprocess.run([sys.executable, os.path.join(ROOT, 'scripts', 'shards.py'), 'merge', str(merged)]
                   + [str(p) for p in parts + parts[:1]] + ['--key', 'task'], check=True, capture_output=True)
    recs = _records(merged)
    assert sorted(r['task'] for r in recs) == sorted(tasks)
    assert all(r['status'] == 'ok' for r in recs)


def test_resume_after_a_kill_while_a_line_was_written(tmp_path):
    """A run that is killed leaves half a line; --resume drops it and runs that task again."""
    out = tmp_path / 'out.jsonl'
    _run(['a', 'b', 'c'], _task, out)
    text = out.read_text()
    out.write_text(text[:-9])
    assert _run(['a', 'b', 'c'], _task, out, resume=True) == 1
    recs = _records(out)
    assert sorted(r['task'] for r in recs) == ['a', 'b', 'c'] and all(r['status'] == 'ok' for r in recs)
    out.write_text(text[:-1])  # only the newline is missing: the record is complete
    assert _run(['a', 'b', 'c', 'd'], _task, out, resume=True) == 1
    assert sorted(r['task'] for r in _records(out)) == ['a', 'b', 'c', 'd']


def test_a_damaged_line_in_the_middle_is_an_error(tmp_path):
    import pytest
    out = tmp_path / 'out.jsonl'
    _run(['a', 'b', 'c'], _task, out)
    lines = out.read_text().splitlines()
    out.write_text('\n'.join([lines[0], lines[1][:5], lines[2]]) + '\n')
    with pytest.raises(ValueError):
        _run(['a', 'b', 'c'], _task, out, resume=True)


def test_empty_and_odd_inputs(tmp_path):
    import pytest
    out = tmp_path / 'out.jsonl'
    assert _run([], _task, out) == 0 and out.read_text() == ''
    assert _run([], _task, out, resume=True) == 0
    assert _run(['a'], _task, tmp_path / 'new.jsonl', resume=True) == 1  # nothing to resume from
    assert _run(['a'], _task, out, shard_spec='3/3') == 0  # more parts than tasks
    for bad in ('0/3', '4/3', '1/0', 'x'):
        with pytest.raises(ValueError):
            runner.shard([1], bad)
    assert runner.parse_only(' 1,, 2 ,\n3 ') == [1, 2, 3]
    with pytest.raises(ValueError):
        runner.parse_only('1,a')


def _odd(t):
    if t == 'exit':
        raise SystemExit(2)
    if t == 'deep':
        def f(n):
            return f(n + 1)
        return f(0)
    if t == 'none':
        return None
    return {'status': 'ok', 'value': {'date': __import__('datetime').date(2020, 2, 29), 'text': "é '\"\n日本", 'big': 10 ** 30, 'nan': float('nan')}}


def test_odd_results(tmp_path):
    out = tmp_path / 'out.jsonl'
    assert _run(['exit', 'deep', 'none', 'fine'], _odd, out, timeout=20) == 4
    recs = {r['task']: r for r in _records(out)}
    assert recs['exit']['status'] == recs['deep']['status'] == recs['none']['status'] == 'crash'
    assert recs['fine']['value']['text'] == "é '\"\n日本" and recs['fine']['value']['date'] == '2020-02-29'


def _unknown(task):
    raise TimeoutError('solver returned unknown: ')


def test_a_solver_without_an_answer_is_a_timeout(tmp_path):
    out = tmp_path / 'out.jsonl'
    _run(['a'], _unknown, out)
    r, = _records(out)
    assert r['status'] == 'timeout' and r['error'].startswith('TimeoutError')
