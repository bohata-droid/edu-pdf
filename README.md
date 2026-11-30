# EduPage – webový stahovač PDF příruček

Webová aplikace založená na původním `stahnout.py` (zde jako `downloader.py`). Do formuláře vložíte HTTPS adresu sekce `help.edupage.org`, aplikace najde články, vykreslí jednotlivé návody přes Chromium a spojí je do jednoho PDF se záložkami. Zároveň nabídne CSV přehled úspěšných článků, chyb a varování.

## Nejjednodušší spuštění: GitHub Codespaces

1. Na GitHubu založte **nový repozitář** (např. `edupage-pdf`) a nahrajte **celý obsah této složky včetně `.devcontainer`**. ZIP nejprve rozbalte.
2. V repozitáři vyberte **Code → Codespaces → Create codespace on main**.
3. Codespace automaticky postaví prostředí včetně Chromium a spustí webový server. V kartě **Ports** otevřete port **8000** (případně se otevře automaticky).
4. Zadejte adresu příručky, klikněte na **Vytvořit příručku PDF** a po dokončení stáhněte PDF.

**Pozor:** GitHub Codespaces není trvalý veřejný hosting. Aplikace funguje během běžícího Codespace; GitHub může mít kvóty nebo účtovat spotřebu podle tarifu. Port ponechte soukromý, pokud nechcete nástroj veřejně zpřístupnit.

## Spuštění na vlastním počítači (Docker)

```bash
docker build -t edupage-pdf .
docker run --rm -p 8000:8000 edupage-pdf
```

Otevřete http://localhost:8000.

## Nasazení na server

Projekt lze nasadit na službu podporující Docker (`Dockerfile`) – musí mít dostatek RAM pro Chromium a musí běžet během celé konverze. Na serveru pak aplikace poběží bez otevřeného Codespace. U bezplatných hostingů zkontrolujte omezení času běhu a paměti. **GitHub Pages samotné nelze použít**: nedokáže spustit Python ani Chromium. Bez přihlášení je vhodné aplikaci hostovat pouze soukromě, protože vytváření PDF spotřebovává zdroje serveru.

## Poznámky

- Vstup je omezen na HTTPS adresy oficiálních domén nápovědy EduPage a musí obsahovat parametr sekce `p=`.
- Předvolby: Docházka zaměstnanců, Suplování a Události.
- Při chybě vykreslení se článek zkusí zpracovat ještě jednou.
- Soubory se ukládají do dočasného úložiště běžícího procesu a dokončené úlohy starší než tři hodiny se mažou při zahájení další úlohy. Restart kontejneru je odstraní také.
- Pokud se nějaký článek nezdaří, PDF obsahuje úspěšně stažené články; v CSV je uvedena chyba. Obrázky se mohou načíst neúplně – i to se zapisuje.
- Zdrojem obsahu zůstává EduPage / aSc; respektujte autorská práva a nepoužívejte nástroj k veřejnému šíření dokumentace.
