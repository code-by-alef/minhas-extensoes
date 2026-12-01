#!/usr/bin/env python3
"""Local Web panel for deterministic URL-driven extension builds."""

from __future__ import annotations

import html
import json
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIST_FILE = ROOT / "personal-extensions.txt"
HOST = "127.0.0.1"
PORT = 8080
JOB_LOCK = threading.Lock()
JOBS: dict[str, "Job"] = {}
LATEST_JOB: str | None = None


@dataclass
class Job:
    id: str
    logs: list[str] = field(default_factory=list)
    running: bool = True
    returncode: int | None = None
    result: dict = field(default_factory=dict)

    def log(self, message: str) -> None:
        self.logs.append(message)
        print(message, flush=True)


def modules() -> list[str]:
    if not LIST_FILE.exists():
        return []
    return [line.strip() for line in LIST_FILE.read_text(encoding="utf-8").splitlines() if line.strip().startswith("src/")]


def json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def run_process(job: Job, command: list[str]) -> int:
    job.log("$ " + " ".join(command))
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        job.log(line.rstrip())
    return process.wait()


def execute_job(job: Job, urls: str, language: str, nsfw: str, auto_push: bool) -> None:
    try:
        command = [sys.executable, str(ROOT / "scripts" / "auto_add_site.py"), "--url", urls, "--lang", language, "--nsfw", nsfw]
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            job.log(line.rstrip())
            if line.startswith("AUTO_ADD_RESULT="):
                job.result = json.loads(line.removeprefix("AUTO_ADD_RESULT="))
        code = process.wait()
        job.returncode = code

        if code == 0 and auto_push and job.result.get("changed"):
            git_commands = [
                ["git", "add", "."],
                ["git", "commit", "-m", "Adiciona extensoes via painel Web"],
                ["git", "push", "origin", "main"],
            ]
            for git_command in git_commands:
                code = run_process(job, git_command)
                if code != 0:
                    job.returncode = code
                    break
        elif not job.result.get("changed"):
            job.log("Nenhuma alteração para commit")
        elif not auto_push:
            job.log("Commit/push automático desativado")
        else:
            job.log("Push não executado porque houve erro no motor")
    except Exception as error:
        job.log(f"ERRO: {error}")
        job.returncode = 1
    finally:
        job.running = False


def new_job(urls: str, language: str, nsfw: str, auto_push: bool) -> Job | None:
    global LATEST_JOB
    with JOB_LOCK:
        if any(job.running for job in JOBS.values()):
            return None
        job = Job(uuid.uuid4().hex)
        JOBS[job.id] = job
        LATEST_JOB = job.id
    thread = threading.Thread(target=execute_job, args=(job, urls, language, nsfw, auto_push), daemon=True)
    thread.start()
    return job


def home_page() -> str:
    items = "".join(
        f'<li><code>{html.escape(module)}</code><button class="remove" data-remove="{html.escape(module)}">Remover</button></li>'
        for module in modules()
    ) or "<li>Nenhuma extensão ativa</li>"
    return PAGE.replace("__MODULES__", items)


PAGE = r'''<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Extensões por URL</title>
<style>
:root{color-scheme:dark;--bg:#0b1020;--panel:#141b2d;--muted:#91a0bb;--accent:#8b7cf6;--green:#37d39a;--border:#293550}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at top left,#1a2040,var(--bg) 55%);color:#eef3ff;font:15px/1.5 system-ui,Segoe UI,sans-serif;min-height:100vh}
main{max-width:1100px;margin:auto;padding:28px 16px 48px}h1{margin:0 0 6px;font-size:clamp(26px,4vw,38px)}p{color:var(--muted)}.grid{display:grid;grid-template-columns:1.25fr .75fr;gap:18px}.card{background:linear-gradient(145deg,#172036,var(--panel));border:1px solid var(--border);border-radius:18px;padding:20px;margin-top:18px;box-shadow:0 16px 45px #0005}
label{display:block;margin:14px 0 6px;font-weight:650}textarea{width:100%;min-height:145px;resize:vertical;background:#0b1220;color:#fff;border:1px solid var(--border);border-radius:12px;padding:13px;font:14px/1.5 ui-monospace,monospace}select{background:#0b1220;color:#fff;border:1px solid var(--border);border-radius:10px;padding:10px;width:100%}.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}.check{display:flex;gap:9px;align-items:center;margin:16px 0;color:var(--muted)}input[type=checkbox]{width:18px;height:18px;accent-color:var(--accent)}button.primary{width:100%;border:0;border-radius:12px;padding:13px;background:linear-gradient(110deg,var(--accent),#5b9cf8);color:white;font-weight:750;font-size:16px;cursor:pointer}button.primary:disabled{opacity:.5;cursor:wait}.hint{font-size:12px;color:var(--muted)}#logs{background:#070b14;border:1px solid #1c2941;border-radius:12px;height:340px;overflow:auto;padding:13px;white-space:pre-wrap;font:12px/1.55 ui-monospace,monospace;color:#b9c9e8}#status{display:inline-block;border-radius:99px;padding:4px 10px;background:#22304a;color:var(--green);font-size:12px}ul{list-style:none;padding:0;margin:0}li{display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:1px solid var(--border);padding:9px 0}code{font-size:12px;color:#c8d6f5;word-break:break-all}.remove{border:1px solid #653e55;background:#351d2b;color:#ff9db5;border-radius:8px;padding:5px 8px;cursor:pointer;font-size:11px}@media(max-width:780px){.grid{grid-template-columns:1fr}.row{grid-template-columns:1fr}main{padding-top:14px}}
</style>
</head>
<body><main>
<h1>Extensões por URL</h1>
<p>Detecção determinística, build Gradle e publicação sem tokens de IA.</p>
<div class="grid"><section>
<div class="card">
<label for="urls">URLs dos sites (uma por linha ou separadas por vírgula)</label>
<textarea id="urls" placeholder="https://exemplo.com&#10;https://outro-site.org"></textarea>
<div class="row"><div><label for="language">Idioma</label><select id="language"><option value="auto">Automático</option><option value="pt-BR">pt-BR</option><option value="en">en</option><option value="es">es</option><option value="ja">ja</option></select></div>
<div><label for="nsfw">NSFW</label><select id="nsfw"><option value="auto">Automático</option><option value="false">Não</option><option value="true">Sim</option></select></div></div>
<label class="check"><input id="push" type="checkbox" checked> Fazer git add, commit e push após compilar</label>
<button id="start" class="primary">Adicionar e compilar</button>
<p class="hint">Sites sem tema suportado recebem diagnóstico em scripts/last_custom_site.txt e não entram na lista.</p>
</div>
<div class="card"><span id="status">Ocioso</span><h2>Logs em tempo real</h2><div id="logs"></div></div>
</section><aside><div class="card"><h2>Extensões ativas</h2><ul id="modules">__MODULES__</ul><p class="hint">Remover exclui apenas o registro da lista, não o código-fonte.</p></div></aside></div>
</main>
<script>
let latest=0,currentJob=null;
const logs=document.getElementById('logs'),status=document.getElementById('status'),button=document.getElementById('start');
function addLog(text){logs.textContent+=(logs.textContent?'\n':'')+text;logs.scrollTop=logs.scrollHeight}
async function refreshModules(){const response=await fetch('/api/extensions');const data=await response.json();const list=document.getElementById('modules');list.innerHTML='';for(const module of data.modules){const li=document.createElement('li'),code=document.createElement('code'),remove=document.createElement('button');code.textContent=module;remove.textContent='Remover';remove.className='remove';remove.dataset.remove=module;li.append(code,remove);list.append(li)}if(!data.modules.length)list.innerHTML='<li>Nenhuma extensão ativa</li>'}
async function poll(){if(!currentJob)return;const response=await fetch('/api/logs?job='+currentJob+'&after='+latest);const data=await response.json();for(const line of data.logs){addLog(line);latest++}status.textContent=data.running?'Executando':'Concluído';button.disabled=data.running;if(!data.running){currentJob=null;refreshModules()}}
button.addEventListener('click',async()=>{const urls=document.getElementById('urls').value.trim();if(!urls){alert('Informe ao menos uma URL');return}button.disabled=true;status.textContent='Executando';logs.textContent='';latest=0;const response=await fetch('/api/add',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({urls,language:document.getElementById('language').value,nsfw:document.getElementById('nsfw').value,push:document.getElementById('push').checked?'1':'0'})});const data=await response.json();if(data.error){addLog(data.error);button.disabled=false;status.textContent='Erro';return}currentJob=data.job;poll()});
document.addEventListener('click',async event=>{if(!event.target.dataset.remove)return;if(!confirm('Remover '+event.target.dataset.remove+' da lista?'))return;await fetch('/api/remove',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:new URLSearchParams({module:event.target.dataset.remove})});refreshModules()});
setInterval(poll,900);
</script></body></html>'''


class Handler(BaseHTTPRequestHandler):
    def reply(self, value, status=200, content_type="application/json; charset=utf-8"):
        data = value if isinstance(value, bytes) else json_bytes(value)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.reply(home_page().encode("utf-8"), content_type="text/html; charset=utf-8")
        elif parsed.path == "/api/extensions":
            self.reply({"modules": modules()})
        elif parsed.path == "/api/logs":
            params = urllib.parse.parse_qs(parsed.query)
            job = JOBS.get(params.get("job", [LATEST_JOB])[0] or "")
            if job is None:
                self.reply({"logs": [], "running": False})
                return
            after = int(params.get("after", ["0"])[0])
            self.reply({"logs": job.logs[after:], "running": job.running, "returncode": job.returncode, "result": job.result})
        else:
            self.reply({"error": "Not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        data = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
        if self.path == "/api/add":
            urls = data.get("urls", [""])[0].strip()
            if not urls:
                self.reply({"error": "Informe ao menos uma URL"}, 400)
                return
            job = new_job(urls, data.get("language", ["auto"])[0], data.get("nsfw", ["auto"])[0], data.get("push", ["1"])[0] == "1")
            if job is None:
                self.reply({"error": "Já existe um build em execução"}, 409)
            else:
                self.reply({"job": job.id})
        elif self.path == "/api/remove":
            module = data.get("module", [""])[0]
            lines = LIST_FILE.read_text(encoding="utf-8").splitlines() if LIST_FILE.exists() else []
            if module not in lines:
                self.reply({"error": "Módulo não está na lista"}, 404)
                return
            LIST_FILE.write_text("\n".join(line for line in lines if line != module) + "\n", encoding="utf-8")
            self.reply({"modules": modules()})
        else:
            self.reply({"error": "Not found"}, 404)

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Painel disponível em http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
