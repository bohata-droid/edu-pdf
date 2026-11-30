"""Webové rozhraní k původnímu stahovači nápovědy EduPage."""
from __future__ import annotations

import csv
import os
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from playwright.sync_api import sync_playwright

from downloader import (DEFAULT, discover, fetch_section, filename,
                        launch_browser, merge_pdfs, normalize_section, render)

app = FastAPI(title="EduPage – PDF příručka", docs_url=None, redoc_url=None)
app.mount('/static', StaticFiles(directory=Path(__file__).parent / 'static'), name='static')
WORKDIR = Path(tempfile.mkdtemp(prefix='edupage-web-'))
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=1)
MAX_JOBS = 10
KEEP_SECONDS = 3 * 3600


class StartRequest(BaseModel):
    url: str = Field(default=DEFAULT, max_length=2048)


def update(job_id: str, **values):
    with LOCK:
        JOBS[job_id].update(values)


def cleanup():
    now = time.time()
    with LOCK:
        expired = [key for key, job in JOBS.items()
                   if job['status'] in {'done', 'error'} and now - job['created'] > KEEP_SECONDS]
        for key in expired:
            JOBS.pop(key)
    for key in expired:
        shutil.rmtree(WORKDIR / key, ignore_errors=True)


def process(job_id: str, url: str, scope: str):
    folder = WORKDIR / job_id
    separate = folder / 'Jednotlive_navody'
    separate.mkdir(parents=True, exist_ok=True)
    successes = []
    errors = 0
    warnings = 0
    try:
        update(job_id, status='running', message='Vyhledávám články…')
        articles = discover(fetch_section(url), url, scope)
        if not articles:
            raise RuntimeError('V této sekci nebyly nalezeny články. Ověřte adresu sekce EduPage.')
        update(job_id, total=len(articles), message=f'Nalezeno {len(articles)} návodů.')
        with (folder / 'Seznam_navodu.csv').open('w', encoding='utf-8-sig', newline='') as report:
            log = csv.writer(report, delimiter=';')
            log.writerow(['Pořadí', 'ID', 'Název', 'URL', 'Soubor', 'Stav', 'Poznámka'])
            with sync_playwright() as p:
                browser = launch_browser(p)
                try:
                    context = browser.new_context(viewport={'width': 1120, 'height': 800}, locale='cs-CZ')
                    page = context.new_page()
                    for i, (article_id, name, link) in enumerate(articles, 1):
                        update(job_id, current=i, message=f'Zpracovávám {i}/{len(articles)}: {name}')
                        pdf = separate / filename(name, i, article_id)
                        exception = ''
                        for attempt in (1, 2):
                            try:
                                title, missing = render(page, link, pdf)
                                successes.append((pdf, title))
                                note = f'Nenačtené obrázky: {missing}' if missing else ''
                                if missing:
                                    warnings += 1
                                log.writerow([i, article_id, title, link, pdf.name,
                                              'VAROVÁNÍ' if missing else 'OK', note])
                                break
                            except Exception as exc:
                                exception = str(exc).replace('\n', ' ')[:500]
                                if attempt == 1:
                                    time.sleep(2)
                        else:
                            errors += 1
                            log.writerow([i, article_id, name, link, '', 'CHYBA', exception])
                        report.flush()
                        update(job_id, completed=i, successful=len(successes), errors=errors, warnings=warnings)
                        time.sleep(0.35)
                finally:
                    browser.close()
        if not successes:
            raise RuntimeError('Nepodařilo se vytvořit PDF žádného návodu. Viz kontrolní seznam.')
        update(job_id, message='Slučuji jednotlivé PDF do příručky…')
        merge_pdfs(successes, folder / 'EduPage_prirucka.pdf')
        update(job_id, status='done', message='Příručka je připravena ke stažení.',
               successful=len(successes), errors=errors, warnings=warnings)
    except Exception as exc:
        update(job_id, status='error', message=str(exc)[:700], errors=errors, warnings=warnings)


@app.get('/')
def home():
    return FileResponse(Path(__file__).parent / 'static' / 'index.html')


@app.post('/api/jobs', status_code=202)
def start(req: StartRequest):
    cleanup()
    try:
        url, scope = normalize_section(req.url.strip() or DEFAULT)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with LOCK:
        active = sum(j['status'] in {'queued', 'running'} for j in JOBS.values())
        if active >= 2 or len(JOBS) >= MAX_JOBS:
            raise HTTPException(429, 'Server právě zpracovává jiné příručky. Zkuste to později.')
        job_id = uuid.uuid4().hex
        JOBS[job_id] = dict(id=job_id, status='queued', created=time.time(),
                            total=0, completed=0, current=0, successful=0,
                            errors=0, warnings=0, message='Čekám na spuštění…')
    POOL.submit(process, job_id, url, scope)
    return {'id': job_id}


@app.get('/api/jobs/{job_id}')
def status(job_id: str):
    with LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(404, 'Úloha nebyla nalezena nebo už vypršela.')
        return {k: v for k, v in job.items() if k != 'created'}


@app.get('/api/jobs/{job_id}/download/{kind}')
def download(job_id: str, kind: str):
    if kind not in {'pdf', 'csv'}:
        raise HTTPException(404)
    with LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(404, 'Úloha nebyla nalezena.')
        if kind == 'pdf' and job['status'] != 'done':
            raise HTTPException(409, 'Příručka ještě není dokončená.')
    name = 'EduPage_prirucka.pdf' if kind == 'pdf' else 'Seznam_navodu.csv'
    path = WORKDIR / job_id / name
    if not path.is_file():
        raise HTTPException(404, 'Soubor zatím není k dispozici.')
    return FileResponse(path, filename=name, media_type='application/pdf' if kind == 'pdf' else 'text/csv')
