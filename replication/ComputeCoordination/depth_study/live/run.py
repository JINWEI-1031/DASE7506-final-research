"""Run real CPU tasks over Windows multiprocessing Pipes, one worker per block."""

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import platform
import sys
import time
from pathlib import Path


NS = 1_000_000
CLOCK = time.perf_counter_ns
CPU = time.process_time_ns
THREAD_CPU = time.thread_time_ns
BASE = Path(__file__).resolve().parent


def send(pipe, body):
    timestamp = CLOCK()
    frame = json.dumps([timestamp, body], separators=(',', ':')).encode('ascii')
    pipe.send_bytes(frame)
    return timestamp, len(frame)


def receive(pipe):
    frame = pipe.recv_bytes()
    recv_ns = CLOCK()
    sent_ns, body = json.loads(frame)
    return body, {'sent_ns': sent_ns, 'recv_ns': recv_ns, 'frame_bytes': len(frame)}


def worker(tasks, results):
    while True:
        body, wire = receive(tasks)
        if body['type'] == 'stop':
            return
        assert body['type'] == 'job'
        start_cpu_ns = THREAD_CPU()
        start_ns = CLOCK()
        digest = hashlib.pbkdf2_hmac('sha256', bytes.fromhex(body['key']),
                                    bytes.fromhex(body['salt']), body['rounds']).hex()
        end_ns = CLOCK()
        work_cpu_ns = THREAD_CPU() - start_cpu_ns
        if body['fault'] == 'bad_digest':
            digest = ('0' if digest[0] != '0' else '1') + digest[1:]
        result = {'type': 'result', 'trial': body['trial'], 'job': body['job'],
                  'version': body['version'], 'token': body['token'], 'digest': digest,
                  'work_start_ns': start_ns, 'work_end_ns': end_ns, 'work_cpu_ns': work_cpu_ns,
                  'dispatch': wire, 'copy': 0, 'rounds': body['rounds']}
        send(results, result)
        if body['fault'] == 'duplicate':
            send(results, {**result, 'copy': 1})


def warmup(control):
    send(control, {'type': 'warm'})
    if not control.poll(5):
        raise TimeoutError('Worker did not warm')
    result, _ = receive(control)
    assert result['trial'] == 'warm' and result['digest'] == hashlib.pbkdf2_hmac(
        'sha256', b'key', b'salt', 1500).hex()


def verdict(body, task, recv_ns, check_ns, deadline, current_version, authorized, token, committed):
    if task is None or task['digest'] != body['digest']:
        return 'bad_digest'
    if body['job'] != 'target':
        return 'owner_on_time' if deadline is None or check_ns < deadline else 'owner_late'
    if body['version'] != current_version:
        return 'stale'
    if not authorized or body['token'] != token:
        return 'unauthorized'
    if committed:
        return 'duplicate'
    if deadline is not None and (recv_ns >= deadline or check_ns >= deadline):
        return 'expired'
    return 'committed'


def serve_trial(control, results, config):
    trial = config['trial']
    offer, hold, expiry, fault = config['arm']
    offsets = config['offsets_ms']
    jobs = config['jobs']
    token = jobs['target']['salt']
    initial_cpu_ns = CPU()
    origin = CLOCK() + 8 * NS
    deadline = None if expiry is None else origin + expiry * NS
    owner_deadline = origin + offsets['owner_deadline'] * NS
    authorized, version, committed = True, 1, False
    state_changes = []
    send(control, {'type': 'armed', 'origin_ns': origin, 'deadline_ns': deadline,
                   'owner_deadline_ns': owner_deadline})
    early_schedule = [('offer_early', offsets['early'] + hold)] if offer != 'late' else []
    notice_schedule = [('notice', offsets['notice'])] if fault != 'missing_notice' else []
    state_schedule = [('state_change', offsets['state_change'])] if fault in {'stale', 'revoked'} else []
    owner_schedule = [('owner', offsets['owner'])]
    if 'blocker' in jobs:
        owner_schedule.append(('blocker', offsets['blocker']))
    events = sorted(early_schedule + notice_schedule + state_schedule + owner_schedule +
                    [('offer_fallback', offsets['fallback'] + hold)], key=lambda item: item[1])
    expected = len(jobs) - int(fault in {'missing_notice', 'client_expiry'}) + int(fault == 'duplicate')
    adjudications = []
    timeout = origin + 3_000 * NS
    while events or len(adjudications) < expected:
        now = CLOCK()
        if now > timeout:
            raise TimeoutError(f'Incomplete trial {trial}: {adjudications!r}, {events!r}')
        if events and now >= origin + events[0][1] * NS:
            event, offset = events.pop(0)
            if event == 'state_change':
                if fault == 'stale':
                    version = 2
                else:
                    authorized = False
                state_changes.append({'applied_ns': CLOCK(), 'version': version, 'authorized': authorized})
            else:
                message = {'type': event, 'due_ns': origin + offset * NS}
                if event.startswith('offer'):
                    issued_offset = offsets['early'] if event == 'offer_early' else offsets['fallback']
                    message.update(version=1, actionable=int(event != 'offer_early' or offer == 'early'),
                                   published_for_ns=origin + issued_offset * NS)
                if event == 'notice':
                    message['token'] = token
                send(control, message)
            continue
        wake_at = origin + events[0][1] * NS if events else timeout
        if len(adjudications) < expected and results.poll(max(0, wake_at - now) / 1e9):
            result, wire = receive(results)
            if result['trial'] != trial:
                raise ValueError(f'Unexpected cross-trial result {result!r}, expected {trial}')
            result_deadline = deadline if result['job'] == 'target' else (
                owner_deadline if result['job'] == 'owner' else None)
            check_start_ns = CLOCK()
            task = jobs.get(result['job'])
            check_ns = CLOCK()
            status = verdict(result, task, wire['recv_ns'], check_ns, result_deadline,
                             version, authorized, token, committed)
            ledger_done_ns = CLOCK()
            if status == 'committed' and deadline is not None and ledger_done_ns >= deadline:
                status = 'expired'
            committed |= status == 'committed'
            adjudications.append({**result, **wire, 'status': status, 'check_start_ns': check_start_ns,
                                  'check_ns': check_ns, 'ledger_done_ns': ledger_done_ns,
                                  'eligible_version': version, 'authorized': authorized})
        elif len(adjudications) == expected and events:
            # No result is required for the remaining scheduled offers.
            time.sleep(max(0, wake_at - now) / 1e9)
    send(control, {'type': 'closed', 'results': adjudications, 'state_changes': state_changes,
                   'authority_cpu_ns': CPU() - initial_cpu_ns, 'closed_ns': CLOCK()})


def authority(control, results):
    boot, _ = receive(control)
    assert boot['type'] == 'warm'
    warm, _ = receive(results)
    send(control, warm)
    while True:
        config, _ = receive(control)
        if config['type'] == 'stop':
            return
        serve_trial(control, results, config)


def dispatch(tasks, trial, job, version, token, fault):
    body = {'type': 'job', 'trial': trial, 'job': job['name'], 'key': job['key'],
            'salt': job['salt'], 'rounds': job['rounds'], 'version': version,
            'token': token, 'fault': fault}
    sent_ns, frame_bytes = send(tasks, body)
    return {'job': job['name'], 'sent_ns': sent_ns, 'frame_bytes': frame_bytes,
            'version': version, 'token': token, 'fault': fault}


def run_trial(control, tasks, config):
    trial, jobs = config['trial'], config['jobs']
    fault = config['arm'][3]
    initial_cpu_ns = CPU()
    send(control, config)
    eligible_quote = token = None
    target_queued = False
    quotes, outgoing = [], []
    qualification_ns = None
    deadline = None
    while control.poll(5):
        message, wire = receive(control)
        event = message['type']
        if event == 'closed':
            return {'trial': trial, 'block': config['block'], 'position': config['position'],
                    'level': config['level'], 'arm': config['arm_name'], 'origin_ns': origin,
                    'deadline_ns': deadline, 'owner_deadline_ns': owner_deadline,
                    'offers_and_notices': quotes, 'dispatches': outgoing, **message,
                    'qualification_ns': qualification_ns, 'policy_cpu_ns': CPU() - initial_cpu_ns}
        if event == 'armed':
            origin, deadline = message['origin_ns'], message['deadline_ns']
            owner_deadline = message['owner_deadline_ns']
        else:
            quotes.append({**message, **wire})
        if event.startswith('offer') and message['actionable'] and eligible_quote is None:
            eligible_quote = message['version']
        if event == 'notice':
            token = message['token']
        if event in {'owner', 'blocker'}:
            outgoing.append(dispatch(tasks, trial, jobs[event], 0, '', 'valid'))
        if eligible_quote is not None and token and not target_queued:
            qualification_ns = CLOCK()
            target_queued = True
            if fault != 'client_expiry' or deadline is None or qualification_ns < deadline:
                worker_fault = fault if fault in {'bad_digest', 'duplicate'} else 'valid'
                outgoing.append(dispatch(tasks, trial, jobs['target'], eligible_quote, token, worker_fault))
    raise TimeoutError(f'Authority did not close {trial}')


def run_block(block, manifest, write):
    context = mp.get_context('spawn')
    read_jobs, write_jobs = context.Pipe(duplex=False)
    read_results, write_results = context.Pipe(duplex=False)
    control, child_control = context.Pipe()
    processes = [context.Process(target=worker, args=(read_jobs, write_results)),
                 context.Process(target=authority, args=(child_control, read_results))]
    started = CLOCK()
    for process in processes:
        process.start()
    child_control.close()
    read_jobs.close()
    write_results.close()
    read_results.close()
    try:
        send(write_jobs, {'type': 'job', 'trial': 'warm', 'job': 'target', 'version': 1,
                          'token': '', 'rounds': 1500, 'key': b'key'.hex(), 'salt': b'salt'.hex(),
                          'fault': 'valid'})
        warmup(control)
        for position, (level, arm_name) in enumerate(block['order']):
            config = {'type': 'trial', 'trial': f"{block['block']:02d}-{position:02d}",
                      'position': position, 'level': level, 'arm_name': arm_name,
                      'block': block['block'], 'arm': manifest['arms'][arm_name],
                      'jobs': block['workloads'][level], 'offsets_ms': manifest['offsets_ms']}
            write(run_trial(control, write_jobs, config))
        send(control, {'type': 'stop'})
        send(write_jobs, {'type': 'stop'})
        for process in processes:
            process.join(5)
            if process.exitcode != 0:
                raise RuntimeError(f'Process {process.pid} did not exit normally: {process.exitcode}')
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join()
        control.close()
        write_jobs.close()
    return {'block': block['block'], 'worker_pid': processes[0].pid, 'authority_pid': processes[1].pid,
            'runtime_s': (CLOCK() - started) / 1e9}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    opts = parser.parse_args()
    manifest = json.loads(opts.manifest.read_text(encoding='utf-8'))
    opts.output.mkdir(parents=True)
    metadata = {'platform': platform.platform(), 'python': sys.version,
                'logical_cpus': os.cpu_count(), 'main_pid': os.getpid(),
                'clock': vars(time.get_clock_info('perf_counter')),
                'manifest_sha256': sha256(opts.manifest), 'source_sha256': sha256(BASE / 'run.py'),
                'sessions': []}
    with (opts.output / 'trials.jsonl').open('x', encoding='utf-8', buffering=1) as stream:
        for block in manifest['blocks']:
            session = run_block(block, manifest, lambda row: stream.write(json.dumps(row, separators=(',', ':')) + '\n'))
            metadata['sessions'].append(session)
            print(f"block {session['block']:02d} finished in {session['runtime_s']:.2f}s", flush=True)
    (opts.output / 'host.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
