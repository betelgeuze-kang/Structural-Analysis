"""Bounded 100-candidate synthetic batch without fault injection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import site
import subprocess
import sys
import time
import traceback

CLOCK=time.monotonic_ns
NS=10**9
SRC_DIGEST="sha256:edf3a6aaafffda268756204e78b3ba6c67580c89d81964eaab81308518ad7b16"
MANIFEST_DIGEST="5a6debdc1ae6936f6c1e08ef89aeddec180984f0dfbe78ebc5ca47124c69e197"
RUN=Path(__file__).resolve().parent
sys.path.insert(0,str(RUN))
from prior_protocol import canonical,decode_case,source_identity,THREAD_ENV

COUNT=100
ARM_SECONDS=240

def sha(b):
    return hashlib.sha256(b).hexdigest()
def load(path):
    return json.loads(path.read_bytes())
def save(p,x):
    raw=canonical(x)+b"\n"
    with p.open("xb") as f: f.write(raw)
def bounded_path(base,name):
    if not isinstance(name,str): raise ValueError("path field must be string")
    p=(base/name).resolve(strict=True)
    if not p.is_relative_to(base.resolve()) or not p.is_file(): raise ValueError("path outside read-only inputs")
    return p

def preimport():
    sys.path[0:0]=["/source/src","/deps/user",*site.getsitepackages()]
    from structural_analysis.api import rc_fiber_frame_direct_control as api
    from structural_analysis.io.neutral.loader import load_neutral_json_bytes as decode
    if not Path(api.__file__).resolve().is_relative_to(Path("/source/src")):
        raise ValueError("source binding")
    return api,decode

class Cutoff(Exception):
    pass

def before(deadline):
    if CLOCK()>=deadline:
        raise Cutoff

def verify_cgroup():
    cg=Path("/bound-cgroup")
    if any((cg/k).read_text().strip()!=v for k,v in
           {"memory.max":"335544320","memory.swap.max":"0"}.items()):
        raise ValueError("sandbox cgroup limits")
    if str(os.getpid()) not in (cg/"cgroup.procs").read_text().split():
        raise ValueError("sandbox direct cgroup membership")
    matches=[line for line in Path("/proc/self/mountinfo").read_text().splitlines()
             if line.split()[4]=="/bound-cgroup" and line.split(" - ",1)[1].split()[0]=="cgroup2"
             and "ro" in line.split()[5].split(",")]
    if len(matches)!=1:
        raise ValueError("sandbox cgroup not read-only")

def candidate(row, out, modules, deadline):
    started=CLOCK()
    verify_cgroup()
    before(deadline)
    loaded=modules or preimport()
    before(deadline)
    imported=CLOCK()
    api,decode=loaded
    casepath=bounded_path(Path("/cases"),row["case_path"])
    raw=casepath.read_bytes()
    if sha(raw)!=row["case_sha256"]: raise ValueError("descriptor byte drift")
    c=decode_case(raw)
    if c["id"]!=row["case_id"]: raise ValueError("case identity")
    modelraw=bounded_path(casepath.parent,c["model_path"]).read_bytes()
    if sha(modelraw)!=row["model_sha256"]: raise ValueError("model byte drift")
    model=decode(modelraw)
    loaded_at=CLOCK()
    before(deadline)
    r=api.analyze_bounded_rc_fiber_direct_control(model,c["targets_m"],**c["options"])
    analyzed=CLOCK()
    b=r.result_artifact_bytes()
    p=json.loads(b)
    ch=r.checkpoint_artifact_bytes() if p["checkpoint"] is not None else None
    exported=CLOCK()
    before(deadline)
    v=api.validate_bounded_rc_fiber_direct_control_artifacts(model,c["targets_m"],result=b,checkpoint=ch,**c["options"]).to_dict()
    validated=CLOCK()
    before(deadline)
    if not v["artifact_contract_pass"] or not v["fresh_source_execution_invoked"] or v["verified_result_hash"]!=p["result_hash"]:
        raise ValueError("fresh verification receipt mismatch")
    ready=all((p["status"]=="ready",p["contract_pass"],v["contract_pass"],v["solver_replay_performed"],
               p["metrics"]["control_work"]["attempted_step_count"]==len(c["targets_m"]),
               v["response_reassembly_verified_count"]==len(c["targets_m"]),
               v["replay_control_work"]==p["metrics"]["control_work"],ch is not None))
    if not ready and not (p["status"] in ("blocked","unsupported") and
            p["contract_pass"] is False and v["contract_pass"] is False):
        raise ValueError("candidate failed verification or has inconsistent classification")
    rawfiles={"result.json":b,"validation.json":canonical(v)}
    if ch is not None: rawfiles["checkpoint.json"]=ch
    for name,artifact in rawfiles.items():
        before(deadline)
        with (out/name).open("xb") as f: f.write(artifact)
    save(out/"receipt.json",dict(case_id=c["id"],pid=os.getpid(),outcome="verified" if ready else "blocked",
        model_sha256=row["model_sha256"],case_sha256=row["case_sha256"], cgroup_membership=True,
        artifacts={n:sha(a) for n,a in rawfiles.items()},targets=len(c["targets_m"]),
        fresh_replay=v["solver_replay_performed"],fresh_validation=v["fresh_source_execution_invoked"],
        work=p["metrics"]["control_work"],reassemblies=v["response_reassembly_verified_count"],
        peak_process_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        cpu_affinity=sorted(os.sched_getaffinity(0)),
        native_threads_at_receipt=len(list(Path("/proc/self/task").iterdir())),
        work_intervals_ns={"analysis":[loaded_at,analyzed],"validation":[exported,validated]},
        timings_ns=dict(import_ns=imported-started,load_ns=loaded_at-imported,analysis_ns=analyzed-loaded_at,
                        export_ns=exported-analyzed,validation_ns=validated-exported,through_retain_ns=CLOCK()-started)))

def load_queue(n):
    raw=Path("/cases/timing-manifest.json").read_bytes()
    if sha(raw)!=MANIFEST_DIGEST: raise ValueError("wrong manifest")
    rows=json.loads(raw)["cases"][:n]
    if len(json.loads(raw)["cases"])!=n or len(rows)!=n or len({x["case_id"] for x in rows})!=n: raise ValueError("queue alignment")
    return rows

def child_entry(row,out,modules,deadline):
    try:
        candidate(row,out,modules,deadline)
        return 0
    except Cutoff:
        return 124
    except Exception as exc:
        save(out/"error.json",{"type":type(exc).__name__,"message":str(exc)[:500]})
        return 2

def kill_group(pid):
    try: os.killpg(pid,signal.SIGKILL)
    except ProcessLookupError: pass

def confirm_group_gone(pid):
    stop=CLOCK()+100_000_000
    while True:
        try: os.killpg(pid,0)
        except ProcessLookupError: return True
        if CLOCK()>=stop: return False
        time.sleep(0.004)

def fork_eligible():
    threads=len(list(Path("/proc/self/task").iterdir()))
    fds=sorted(int(x.name) for x in Path("/proc/self/fd").iterdir() if x.exists())
    return threads==1 and not (set(fds)-{0,1,2}),threads,fds

def check_receipt(out,row,st):
    receipt_raw=(out/"receipt.json").read_bytes()
    r=json.loads(receipt_raw)
    needed={"result.json","checkpoint.json","validation.json"}
    if r["pid"]!=st["child_pid"] or r["case_id"]!=row["case_id"] or r["model_sha256"]!=row["model_sha256"] or r["case_sha256"]!=row["case_sha256"]:
        raise ValueError("child receipt identity mismatch")
    if set(r["artifacts"])!=needed or r["outcome"]!="verified":
        raise ValueError("nonready or incomplete verification")
    for name,h in r["artifacts"].items():
        b=(out/name).read_bytes()
        actual=sha(b)
        if actual!=h:
            return dict(outcome="artifact_invalid",expected_sha256=h,observed_sha256=actual,artifact=name)
    return dict(outcome="verified",receipt_sha256=sha(receipt_raw))

def simulate(start,deadline,slots):
    if os.environ.get("RC_PRELOAD_SANDBOX")!="yes" or slots not in (1,2):
        raise ValueError("bounded sandbox required")
    cpus=sorted(os.sched_getaffinity(0))
    if cpus!=[2,3]: raise ValueError("exactly two shared affinity CPUs required")
    rows=load_queue(COUNT)
    verify_cgroup()
    source=source_identity(Path("/source"))
    if source["source_sha256"]!=SRC_DIGEST: raise ValueError("candidate source drift")
    t=CLOCK()
    modules=preimport()
    preload_ns=CLOCK()-t
    states=[{"ordinal":i,"case_id":r["case_id"],"outcome":"not_started",
             "injected_fault":None} for i,r in enumerate(rows,1)]
    active={}
    next_row=0
    peak=0
    affected_while_sibling_live=[]
    try:
        while active or next_row<len(rows):
            while len(active)<slots and next_row<len(rows) and CLOCK()<deadline:
                index=next_row
                st=states[index]
                ordinal=index+1
                job=rows[index]
                out=Path("/output")/f"{ordinal:03d}"
                out.mkdir()
                eligible,threads,_=fork_eligible()
                if not eligible: raise RuntimeError("fork preflight refused; no production fallback")
                launch_at=CLOCK()
                if launch_at>=deadline: break
                next_row+=1
                finish_by=min(deadline,launch_at+12*NS)
                pid=os.fork()
                if pid==0:
                    os.setpgid(0,0)
                    os._exit(child_entry(job,out,modules,finish_by))
                try:
                    os.setpgid(pid,pid)
                    if os.getpgid(pid)!=pid: raise RuntimeError("child group not owned")
                except ProcessLookupError:
                    pass
                st.update(child_pid=pid,parent_threads=threads,launch_elapsed_ns=launch_at-start,
                          case_deadline_elapsed_ns=finish_by-start)
                active[pid]=(st,job,out,finish_by,False)
                peak=max(peak,len(active))
            if not active:
                if next_row==len(rows) or CLOCK()>=deadline: break
            advanced=False
            for pid,(st,job,out,finish_by,sent_kill) in list(active.items()):
                observed=os.waitid(os.P_PID,pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
                if observed is None:
                    if not sent_kill and CLOCK()>=finish_by:
                        st["kill_sent_elapsed_ns"]=CLOCK()-start
                        kill_group(pid)
                        active[pid]=(st,job,out,finish_by,True)
                    continue
                observed_at=CLOCK()
                advanced=True
                del active[pid]
                # Keep the PID reserved until the private group has been signalled.
                kill_group(pid)
                _,status=os.waitpid(pid,0)
                code=os.waitstatus_to_exitcode(status)
                group_gone=confirm_group_gone(pid)
                st.update(exit_code=code,reaped=True,group_gone=group_gone,
                          reap_elapsed_ns=CLOCK()-start)
                if not group_gone: raise RuntimeError("candidate process group not cleared")
                if sent_kill or code==124 or observed_at>=finish_by or CLOCK()>=deadline:
                    st["outcome"]="timeout"
                elif code==86:
                    st["outcome"]="crash"
                elif code!=0:
                    st["outcome"]="failed"
                else:
                    try:
                        v=check_receipt(out,job,st)
                    except (ValueError,OSError,KeyError,TypeError) as exc:
                        st.update(outcome="failed",reason=str(exc)[:350])
                    else:
                        t=CLOCK()
                        if t>=finish_by or t>=deadline:
                            st["outcome"]="timeout"
                        elif v["outcome"]=="verified":
                            st.update(v,verified_elapsed_ns=t-start)
                        else:
                            st.update(v)
                st["terminal_elapsed_ns"]=CLOCK()-start
                if st["outcome"] in ("timeout","crash","artifact_invalid") and active:
                    affected_while_sibling_live.append({"ordinal":st["ordinal"],
                        "other_launched_ordinals":[o[0]["ordinal"] for o in active.values()]})
            if not advanced:
                time.sleep(0.004)
    finally:
        # On exceptions, no active child is left for the following case.
        for pid in list(active):
            kill_group(pid)
        for pid in list(active):
            try: os.waitpid(pid,0)
            except ChildProcessError: pass
    counts={k:sum(r["outcome"]==k for r in states) for k in ("verified","crash","artifact_invalid","failed","timeout","not_started")}
    counts.update(planned=COUNT,attempted=COUNT-counts["not_started"])
    other_children=[]
    for task in Path("/proc").iterdir():
        if not task.name.isdigit() or int(task.name)==os.getpid(): continue
        try:
            fields=(task/"status").read_text().splitlines()
            ppid=next(int(line.split()[1]) for line in fields if line.startswith("PPid:"))
            if ppid==os.getpid():
                other_children.append(int(task.name))
        except (OSError,StopIteration,ValueError):
            pass
    save(Path("/output/report.json"),dict(parent_pid=os.getpid(),schema_version="rc-clean-100-pool.v1",
        slots=slots,cpu_affinity=cpus,parent_threads=1,budget_ns=deadline-start,
        cgroup_membership=True,manifest_sha256=MANIFEST_DIGEST,source_sha256=source["source_sha256"],preload_ns=preload_ns,
        counts=counts,rows=states,
        verified_by_30=sum(r.get("verified_elapsed_ns",30*NS)<30*NS for r in states),
        verified_by_60=sum(r.get("verified_elapsed_ns",60*NS)<60*NS for r in states),
        peak_active_jobs=peak,remaining_direct_children=sorted(other_children),
        fault_completion_with_other_slot=affected_while_sibling_live,
        scope="synthetic direct-control; preloaded module parent; each case fresh; no retries",
        elapsed_before_report_write_ns=CLOCK()-start))

def launch(source,inputs,out,slots,seconds):
    if seconds!=ARM_SECONDS or slots not in (1,2): raise ValueError("benchmark bound")
    start=CLOCK();deadline=start+int(seconds*NS)
    source,inputs,out=map(lambda p:Path(p).resolve(),(source,inputs,out))
    out.mkdir(exist_ok=False)
    cmd=["/usr/bin/bwrap","--unshare-all","--die-with-parent","--clearenv",
         "--ro-bind","/usr","/usr","--ro-bind","/lib","/lib","--ro-bind-try","/lib64","/lib64",
         "--ro-bind-try","/etc/ld.so.cache","/etc/ld.so.cache","--proc","/proc","--dev","/dev","--tmpfs","/tmp",
         "--ro-bind",str(source),"/source","--ro-bind",str(inputs),"/cases","--ro-bind",str(RUN),"/app",
         "--bind",str(out),"/output"]
    deps=Path(site.getusersitepackages())
    if deps.is_dir(): cmd.extend(["--ro-bind",str(deps),"/deps/user"])
    for key,value in (THREAD_ENV|{"HOME":"/tmp","TMPDIR":"/tmp","PATH":"/usr/bin:/bin","RC_PRELOAD_SANDBOX":"yes"}).items():
        cmd.extend(["--setenv",key,value])
    current=Path("/proc/self/cgroup").read_text().strip()
    if current!=os.environ["RC_EXPECTED_CGROUP"] or not current.startswith("0::/"):
        raise ValueError("launcher outside expected cgroup")
    cg=Path("/sys/fs/cgroup"+current[3:])
    cmd.extend(["--ro-bind",str(cg),"/bound-cgroup"])
    cmd += ["/usr/bin/python3","-I","-S","-B","/app/pool.py","_batch",str(start),str(deadline),str(slots)]
    with (out/"stderr.log").open("xb") as err:
        proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=err,start_new_session=True)
        try:
            code=proc.wait(timeout=max(0,(deadline-CLOCK())/NS)+1.5)
        except (subprocess.TimeoutExpired,KeyboardInterrupt):
            try: os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait(timeout=1)
            raise RuntimeError("batch supervisor hard timeout")
    if code!=0: raise RuntimeError(f"isolated batch failed: {code}")
    d=load(out/"report.json")
    host_elapsed=CLOCK()-start
    save(out/"host.json",dict(slots=slots,program_elapsed_ns=host_elapsed,
                              after_deadline_control_ns=max(0,host_elapsed-(deadline-start)),exit_code=code))
    print(json.dumps({"slots":slots,"counts":d["counts"],"program_elapsed_ns":host_elapsed,
                      "preload_ns":d["preload_ns"]},sort_keys=True),flush=True)

def main():
    if len(sys.argv)>1 and sys.argv[1].startswith("_"):
        if os.environ.get("RC_PRELOAD_SANDBOX")!="yes": raise SystemExit("sandbox required")
        if sys.argv[1]=="_batch":
            simulate(*map(int,sys.argv[2:5]));return 0
        raise ValueError("private mode")
    ps=argparse.ArgumentParser()
    ps.add_argument("--source",required=True)
    ps.add_argument("--inputs",required=True)
    ps.add_argument("--output",required=True)
    ps.add_argument("--slots",required=True,type=int,choices=(1,2))
    ps.add_argument("--seconds",type=float,default=ARM_SECONDS)
    args=ps.parse_args()
    launch(args.source,args.inputs,args.output,args.slots,args.seconds)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
