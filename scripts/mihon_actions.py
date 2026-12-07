"""Observe the source workflow, its per-module report and the distribution catalog."""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from mihon_git import REPOSITORY

WORKFLOW = "build-personal-repo.yml"
FIELDS = "databaseId,url,headSha,status,conclusion,attempt,jobs"
RUN_URL = "https://github.com/" + REPOSITORY + "/actions/runs/"
PROBLEMS = {"missing":"módulo ausente", "invalid":"caminho inválido", "duplicate":"duplicado",
            "compile":"compilação", "lint":"lint", "signing":"assinatura", "artifact":"artefato inválido"}
TRANSIENT = re.compile(r"timed? ?out|timeout|connection reset|temporar|HTTP (?:429|50[0234])|remote end hung up|"
                       r"could not resolve host|connection refused|unable to access.*502", re.I)


def gh(*args):
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={**os.environ, "GH_PROMPT_DISABLED":"1"}, timeout=55)
    if proc.returncode:
        raise ValueError(proc.stderr.strip()[:500] or "GitHub indisponível")
    return proc.stdout.strip()


def head():
    return gh("api", "repos/"+REPOSITORY+"/commits/main", "--jq", ".sha")


def catalog():
    return json.loads(gh("api", "repos/"+REPOSITORY+"/contents/index.min.json?ref=repo",
                         "-H", "Accept: application/vnd.github.raw+json"))


def inspect(sha, run_id=None):
    if not run_id:
        runs = json.loads(gh("run", "list", "-R", REPOSITORY, "--workflow", WORKFLOW, "--commit", sha,
                             "--branch", "main", "--event", "push", "--json", "databaseId", "--limit", "1"))
        if not runs:
            return {"headSha":sha, "status":"queued", "jobs":[]}
        run_id = runs[0]["databaseId"]
    run = json.loads(gh("run", "view", str(run_id), "-R", REPOSITORY, "--json", FIELDS))
    if run["headSha"] != sha:
        raise ValueError("O commit da execução diverge do commit enviado.")
    if run["status"] != "completed":
        return run
    artifacts = json.loads(gh("api", f"repos/{REPOSITORY}/actions/runs/{run_id}/artifacts",
                              "--jq", "[.artifacts[] | select(.expired == false) | .name]"))
    for name, filename in (("mihon-publication","publication.json"), ("mihon-build","build.json")):
        if name in artifacts:
            with tempfile.TemporaryDirectory() as folder:
                gh("run", "download", str(run_id), "-R", REPOSITORY, "-n", name, "-D", folder)
                report = json.loads((Path(folder)/filename).read_text(encoding="utf-8"))
            if report["commit"] != sha:
                raise ValueError("Relatório de outro commit.")
            run["modules"] = report["modules"]
            break
    if run.get("conclusion") != "success":
        failed = [(job["name"], step["name"]) for job in run["jobs"] for step in job["steps"]
                  if step["conclusion"] == "failure"]
        run["failedJob"], run["step"] = failed[0] if failed else ("", run["conclusion"])
        log = gh("run", "view", str(run_id), "-R", REPOSITORY, "--log-failed")
        lines = [s.split("\t")[-1] for s in log.splitlines()]
        errors = [s for s in lines if re.search(r"FileNotFoundError:|##\[error\]|fatal:|Error:|Missing GitHub Secret", s)
                  and "exit code" not in s and not s.lstrip().startswith("raise ")]
        run["reason"] = " ".join(errors[-3:])[:550]
        missing = re.search(r"Extension does not exist: (src/[\w/]+)", run["reason"])
        run["blocker"] = missing[1] if missing else ""
    return run


def apply(outcome, run, index):
    module = outcome["module"]
    rows = run.get("modules", [])
    row = next((r for r in rows if r["module"] == module and r["status"] != "duplicate"), {})
    state = row.get("status")
    failed = run.get("conclusion") not in (None, "", "success")
    partial = any(r["status"] in PROBLEMS for r in rows)
    outcome.update(commit=run["headSha"], runId=run.get("databaseId"), runUrl=run.get("url", ""),
                   remoteStatus=run["status"], remoteModule=state or "", retryAction="observe",
                   stage="catálogo", category="acompanhamento", published=False)
    verified = any(i["pkg"] == outcome.get("package") and str(i["code"]) == str(outcome.get("version")) for i in index)
    active = run["status"] != "completed"
    compiled = any(j["name"] == "build" and j["conclusion"] == "success" for j in run["jobs"])
    if active:
        msg = ("Compilação remota concluída. Aguardando publicação." if compiled else
               "Workflow em execução." if run["status"] == "in_progress" else "Workflow aguardando execução.")
    elif state in PROBLEMS:
        msg = f"{module} · {PROBLEMS[state]} · {row.get('reason','')}"
        outcome.update(category=PROBLEMS[state], retryAction="fix")
    elif failed:
        blocker = run.get("blocker")
        prefix = f"Bloqueado por {blocker}. O build de {module} não iniciou. " if blocker and blocker != module else ""
        msg = f"{prefix}{run.get('step','Workflow')}: {run.get('reason') or run['conclusion']}"
        action = "retry-publish" if run.get("failedJob") == "publish" and TRANSIENT.search(msg) else "fix"
        outcome.update(category="workflow", retryAction=action)
    elif verified:
        msg = "Versão confirmada no catálogo." + (" Publicação parcial do lote." if partial else " Publicação concluída.")
        outcome.update(category="", published=True, retryAction="")
    elif state in ("ready", "built", "unchanged", None):
        msg = "Versão aguardando confirmação no catálogo." if state == "ready" else "A versão solicitada ainda não consta no catálogo."
        outcome.update(category="catálogo", retryAction="observe" if state == "ready" else "dispatch")
    else:
        msg = "A publicação ainda não foi confirmada."
    outcome.update(error=msg if outcome["category"] else None, message=msg, partial=partial)


def monitor(outcomes, log, *, retry=False, polls=9, interval=20):
    first = outcomes[0]
    try:
        sha = first.get("commit") or head()
        run_id = first.get("runId")
        retry_count = int(first.get("remoteRetries") or 0)
        last = None
        for tick in range(polls):
            run = inspect(sha, run_id)
            index = catalog() if run["status"] == "completed" else []
            for outcome in outcomes:
                apply(outcome, run, index)
            if retry and tick == 0 and first["retryAction"] in ("fix", "dispatch", "retry-publish"):
                current = head()
                if current != sha:
                    sha, run_id = current, None
                    for outcome in outcomes:
                        outcome.update(commit=sha, runId=None, remoteRetries=0)
                    continue
                if first["retryAction"] == "retry-publish" and max(retry_count, int(run.get("attempt", 1))-1) < 2:
                    gh("run", "rerun", str(run["databaseId"]), "--failed", "-R", REPOSITORY)
                elif first["retryAction"] == "dispatch" and retry_count < 2:
                    result = gh("workflow", "run", WORKFLOW, "-R", REPOSITORY, "--ref", "main",
                                "-f", "modules="+" ".join(o["module"] for o in outcomes))
                    match = re.search(re.escape(RUN_URL)+r"(\d+)", result)
                    if not match:
                        raise ValueError("Retentativa solicitada. Confira o identificador da execução no GitHub.")
                    run_id = int(match[1])
                else:
                    break
                for outcome in outcomes:
                    outcome.update(remoteRetries=retry_count+1, runId=run_id or run["databaseId"])
                retry = False
                time.sleep(interval)
                continue
            stamp = (run.get("databaseId"), run["status"], first.get("message"))
            if stamp != last:
                log(first["message"] + " " + run.get("url",""))
                last = stamp
            if run["status"] == "completed" and not any(o["category"] == "catálogo" and
                                                         o["retryAction"] == "observe" for o in outcomes):
                break
            if tick+1 < polls:
                time.sleep(interval)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        for outcome in outcomes:
            outcome.update(stage="catálogo", category="acompanhamento", error=str(error), retryAction="observe")
