import csv, hashlib, json, statistics, sys
from pathlib import Path

P=Path(__file__).resolve().parent
OUT=P/'out'
MAN='5a6debdc1ae6936f6c1e08ef89aeddec180984f0dfbe78ebc5ca47124c69e197'
SRC='sha256:edf3a6aaafffda268756204e78b3ba6c67580c89d81964eaab81308518ad7b16'
N=10**9
ARMS=('1-1','1-2','2-2','2-1')
ART=('result.json','checkpoint.json','validation.json')
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p): return json.loads(p.read_bytes())
def scalar(p): return p.read_text().strip()
def counters(p): return {k:int(v) for k,v in (x.split() for x in p.read_text().splitlines())}
def delta(a,b):
    assert a.keys()==b.keys()
    return {k:b[k]-v for k,v in a.items()}

def check():
    manifest=P/'inputs/timing-manifest.json'
    assert sha(manifest)==MAN
    rows=read(manifest)['cases']
    assert len(rows)==len({r['case_id'] for r in rows})==100
    for row in rows:
        p=manifest.parent/row['case_path']
        assert sha(p)==row['case_sha256']
        case=read(p)
        assert case['id']==row['case_id'] and sha(p.parent/case['model_path'])==row['model_sha256']
    baseline={}
    table={}
    proofs=[]
    for key in ARMS:
        a=OUT/key
        c=OUT/(key+'-cap')
        h=read(a/'host.json')
        d=read(a/'report.json')
        slots=int(key[-1])
        assert h['slots']==d['slots']==slots==d['peak_active_jobs']
        assert d['budget_ns']==240*N and d['cpu_affinity']==[2,3] and d['parent_threads']==1
        assert d['remaining_direct_children']==[] and not d['fault_completion_with_other_slot']
        assert d['manifest_sha256']==MAN and d['source_sha256']==SRC and d['cgroup_membership'] is True
        assert d['counts']==dict(planned=100,attempted=100,verified=100,failed=0,crash=0,artifact_invalid=0,timeout=0,not_started=0)
        assert len(d['rows'])==100
        assert h['exit_code']==h['after_deadline_control_ns']==0
        for suffix in ('','.after'):
            assert scalar(c/('memory.max'+suffix))=='335544320'
            assert scalar(c/('memory.swap.max'+suffix))=='0'
            assert scalar(c/('cpu.allowed_list'+suffix)) in ('2-3','2,3')
        for name,val in {'scope.complete':'recorded','scope.verified':'verified','scope.loadstate.final':'not-found',
                         'command.exit_code':'0','launcher.exit_code':'0'}.items():
            assert scalar(c/name)==val
        mem=delta(counters(c/'memory.events.before'),counters(c/'memory.events.after'))
        assert mem==counters(c/'memory.events.delta') and not any(mem.values())
        cpu=delta(counters(c/'cpu.stat.before'),counters(c/'cpu.stat.after'))
        assert cpu['usage_usec']>0
        peak=int(scalar(c/'memory.peak.after'))
        assert 0<peak<335544320
        times=[]
        phase=[]
        for ordinal,(row,decl) in enumerate(zip(d['rows'],rows,strict=True),1):
            assert row['ordinal']==ordinal and row['case_id']==decl['case_id'] and row['outcome']=='verified'
            assert row['injected_fault'] is None and row['reaped'] is True and row['group_gone'] is True and row['exit_code']==0
            t=row['verified_elapsed_ns']
            assert row['launch_elapsed_ns'] < row['reap_elapsed_ns'] <= t <= row['terminal_elapsed_ns'] < row['case_deadline_elapsed_ns'] <= d['budget_ns']
            times.append(t)
            job=a/f'{ordinal:03d}'
            assert {p.name for p in job.iterdir()}==set(ART)|{'receipt.json'}
            rec=read(job/'receipt.json')
            assert row['receipt_sha256']==sha(job/'receipt.json')
            assert rec['case_id']==decl['case_id'] and rec['case_sha256']==decl['case_sha256'] and rec['model_sha256']==decl['model_sha256']
            assert rec['pid']==row['child_pid'] and rec['fresh_replay'] is True and rec['fresh_validation'] is True
            assert rec['cpu_affinity']==[2,3] and rec['native_threads_at_receipt']==1 and rec['cgroup_membership'] is True
            assert rec['targets']==rec['reassemblies']==rec['work']['attempted_step_count']==3
            dig={f:sha(job/f) for f in ART}
            assert dig==rec['artifacts']
            if key==ARMS[0]:
                baseline[ordinal]=dig
                result=read(job/'result.json')
                validation=read(job/'validation.json')
                assert result['status']=='ready' and result['contract_pass'] is True and validation['contract_pass'] is True
                assert validation['solver_replay_performed'] is True and validation['verified_result_hash']==result['result_hash']
            else:
                assert baseline[ordinal]==dig
            proofs.append([key,ordinal,decl['case_id'],decl['case_sha256'],decl['model_sha256'],*(dig[name] for name in ART),t])
            for interval in rec['work_intervals_ns'].values():
                phase.extend([(interval[0],1),(interval[1],-1)])
        count=lambda s:sum(t<s*N for t in times)
        assert d['verified_by_30']==count(30) and d['verified_by_60']==count(60)
        active=prev=overlap=0
        for time,change in sorted(phase):
            if active>=2: overlap+=time-prev
            active+=change
            assert 0<=active<=slots
            prev=time
        assert active==0 and bool(overlap)==(slots==2)
        overall=h['program_elapsed_ns']/N
        assert max(times)/N <= overall
        table[key]=dict(verify_30=count(30),verify_60=count(60),verify_100_seconds=max(times)/N,program_seconds=overall,
                        scoped_command_seconds=float(scalar(c/'timing.elapsed_seconds')),
                        cpu_core_seconds=cpu['usage_usec']/1e6, cpu_stats_delta=cpu, leaf_cpu_max=scalar(c/'cpu.max.after'),
                        peak_bytes=peak, peak_mib=peak/2**20, mem_events=mem, active_phase_overlap_seconds=overlap/N,
                        load_before=scalar(OUT/(key+'.host-load.before')),load_after=scalar(OUT/(key+'.host-load.after')))
    ratios = [table[f"{n}-2"]["program_seconds"] / table[f"{n}-1"]["program_seconds"]
              for n in (1, 2)]
    output = {
        "arms": table,
        "paired_time_reduction_pct": [(1 - ratio) * 100 for ratio in ratios],
        "median_paired_time_reduction_pct": (1 - statistics.median(ratios)) * 100,
        "cross_arm_raw_rehashed": len(proofs) * len(ART),
        "pairwise_to_one_reference": 300 * len(ART),
        "benchmark_verified_candidates_per_arm": 100,
    }
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open("x") as fp:
            writer = csv.writer(fp)
            writer.writerow([
                "arm", "ordinal", "case_id", "case_sha256", "model_sha256",
                *(name + "_sha256" for name in ART), "verified_elapsed_ns",
            ])
            writer.writerows(proofs)
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    check()
