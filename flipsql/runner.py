# SPDX-License-Identifier: MIT
"""Process-per-task runner shared by the experiment scripts.

Each task runs in its own forked process under a wall-clock limit, so a solver that
ignores its own timeout, or a crash of the interpreter, costs only that task. Records are
written as JSON lines as tasks finish, and the parent keeps up to ``workers`` tasks
running.

One run can be split over several instances (on one machine or several):

  --shard K/N   keep every N-th task starting at the K-th, in task order; tasks of one
                problem are adjacent in the benchmarks, so interleaving spreads a
                problem with slow pairs over all shards;
  --resume      append to the output and skip tasks that already have a record, so a
                stopped run continues where it was;
  --only        comma-separated line numbers, or @FILE holding them.

``scripts/shards.py`` starts N instances of a script with ``--shard K/N`` and merges
their outputs (one record per key, later shards and later records win).
"""
from __future__ import annotations

import json
import multiprocessing as mp
import multiprocessing.connection
import os
import re
import time
import traceback
import types


def add_arguments(ap, workers=12, timeout=600, only=True):
    ap.add_argument('--workers', type=int, default=workers, help='parallel processes, one task each')
    ap.add_argument('--timeout', type=int, default=timeout, help='wall-clock seconds per task')
    ap.add_argument('--shard', default=None, metavar='K/N', help='run only the K-th of N interleaved parts')
    ap.add_argument('--resume', action='store_true', help='append to OUT and skip tasks it already has')
    if only:
        ap.add_argument('--only', default=None, help='comma-separated line numbers, or @FILE with them')


def set_dialect(bench, dbms=None):
    """Tell the checker the target DBMS (FLIP_DBMS): ``dbms``, else the one of the benchmark."""
    names = {'leetcode': 'mysql', 'calcite': 'postgres', 'tpch': 'postgres', 'bird': 'sqlite'}
    if dbms in (None, 'none'):
        dbms = next((d for n, d in names.items() if n in os.path.basename(bench).lower()), None)
    if dbms:
        os.environ['FLIP_DBMS'] = dbms


def exact_round_if(refuted, run, sqls):
    """Run ``run()``; if ``refuted(record)`` and the queries round, run it again with exact
    rounding (FLIP_EXACT_ROUND, see _patches item 12): the first run's witness may differ
    only before rounding. The repeated record is marked ``exact_round``."""
    out = run()
    if not refuted(out) or not all(re.search(r'\bROUND\s*\(|\bAS\s+DECIMAL', q, re.I) for q in sqls):
        return out
    os.environ['FLIP_EXACT_ROUND'] = '1'
    try:
        return {**run(), 'exact_round': True}
    finally:
        del os.environ['FLIP_EXACT_ROUND']


def parse_only(spec):
    """Line numbers from '1,2,3' or '@file' (commas or whitespace); None without a spec.
    An empty list (e.g. --only "$(cat empty.txt)") selects nothing, not everything."""
    if spec is None:
        return None
    if spec.startswith('@'):
        spec = open(spec[1:]).read()
    return [int(x) for x in spec.replace(',', ' ').split()]


def parse_shard(spec):
    if not spec:
        return None
    k, n = (int(x) for x in spec.split('/'))
    if not 1 <= k <= n:
        raise ValueError(f'bad shard {spec!r}: need 1 <= K <= N')
    return k, n


def shard(items, spec):
    """The K-th of N interleaved parts of ``items`` (all of them without a spec)."""
    items = list(items)
    s = parse_shard(spec)
    return items if s is None else items[s[0] - 1::s[1]]


def existing_keys(path, record_key):
    if not os.path.exists(path):
        return set()
    keys = set()
    for line in open(path):
        if line.strip():
            keys.add(record_key(json.loads(line)))
    return keys


def drop_half_line(path):
    """A run that was killed while it wrote a record leaves a last line without a newline: finish the line if
    the record is complete, else remove it, so that --resume runs the task again."""
    if not os.path.exists(path):
        return
    with open(path, 'rb+') as f:
        text = f.read()
        if not text or text.endswith(b'\n'):
            return
        start = text.rfind(b'\n') + 1
        try:
            json.loads(text[start:])
            f.write(b'\n')
        except ValueError:
            f.truncate(start)


def _child(fn, task, conn):
    def send(part):
        if not isinstance(part, dict):
            raise TypeError(f'the result is {type(part).__name__}, not a dict')
        conn.send(('part', part))
    try:
        res = fn(task)
        if isinstance(res, types.GeneratorType):
            for part in res:
                send(part)
        else:
            send(res)
    except Exception as e:  # noqa: BLE001
        # the checker raises TimeoutError when the solver stops without an answer
        conn.send(('part', {'status': 'timeout' if isinstance(e, TimeoutError) else 'crash',
                            'error': f'{type(e).__name__}: {e}'[:300],
                            'trace': traceback.format_exc()[-1500:]}))
    conn.send(('done', None))
    conn.close()


def _timeout(task, rec):
    return {**rec, 'status': 'timeout'}


def _crash(task, rec):
    return {**rec, 'status': 'crash', 'error': 'no result'} if 'status' not in rec else rec


def run(tasks, fn, out, *, workers, timeout, key, record_key=None, decorate=None, on_timeout=_timeout,
        on_crash=_crash, shard_spec=None, resume=False, progress=50):
    """Run ``fn(task)`` for every task, each in a forked process, writing one JSON record
    per task to ``out``.

    fn returns a dict, or yields dicts that are merged in order; with a generator, the
    parts received before a timeout or crash are kept. ``key(task)`` identifies a task and
    ``record_key(record)`` the task of a written record (needed for ``resume``).
    ``decorate(task, record)`` adds identifying fields to every record. ``on_timeout`` and
    ``on_crash`` map (task, partial record) to the record written when the task is killed
    after ``timeout`` seconds or its process dies without finishing.
    Returns the number of records written."""
    tasks = shard(tasks, shard_spec)
    skipped = 0
    if resume:
        if record_key is None:
            raise ValueError('resume needs record_key')
        drop_half_line(out)
        have = existing_keys(out, record_key)
        before = len(tasks)
        tasks = [t for t in tasks if key(t) not in have]
        skipped = before - len(tasks)
    print(f'{len(tasks)} tasks' + (f' ({skipped} already in {out})' if resume else '')
          + (f', shard {shard_spec}' if shard_spec else ''), flush=True)
    ctx = mp.get_context('fork')
    pending = list(tasks)
    running = {}  # connection -> (process, task, start, partial record)
    done, start = 0, time.time()
    with open(out, 'a' if resume else 'w') as fout:

        def finish(conn, rec):
            nonlocal done
            proc, task = running.pop(conn)[:2]
            if proc.is_alive():
                proc.kill()
            proc.join()
            conn.close()
            if decorate is not None:
                decorate(task, rec)
            fout.write(json.dumps(rec, default=str) + '\n')
            fout.flush()
            done += 1
            if progress and done % progress == 0:
                print(f'{done} done, {len(pending)} queued, {time.time() - start:.0f}s', flush=True)

        while pending or running:
            while pending and len(running) < workers:
                task = pending.pop(0)
                parent, child = ctx.Pipe(duplex=False)
                proc = ctx.Process(target=_child, args=(fn, task, child))
                proc.start()
                child.close()
                running[parent] = (proc, task, time.time(), {})
            for conn in mp.connection.wait(list(running), timeout=0.2):
                proc, task, _, rec = running[conn]
                try:
                    while conn.poll():
                        kind, val = conn.recv()
                        if kind == 'done':
                            finish(conn, rec)
                            break
                        rec.update(val)
                except (EOFError, OSError):
                    finish(conn, on_crash(task, rec))
            now = time.time()
            for conn, (proc, task, t0, rec) in list(running.items()):
                if now - t0 > timeout:
                    finish(conn, on_timeout(task, rec))
    print(f'finished {done} tasks in {time.time() - start:.0f}s', flush=True)
    return done
