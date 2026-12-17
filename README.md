# Koupě bytu a domu – Zlínský kraj

Každý den stáhne nabídky bytů a domů na prodej (Bazoš, iDNES Reality, Bezrealitky, Sreality) a sleduje historii cen. Ke každé nabídce dohledá vybavení, patro a vzdálenost od centra Zlína. Výsledek zobrazí jako web na GitHub Pages.

## Zprovoznění
1. Nahrajte všechny soubory do nového repozitáře (např. `koupe-zlin`). Repozitář musí být veřejný, jinak na bezplatném účtu Pages nepůjdou.
2. V `config.yaml` přepište `VAS@EMAIL.cz` svým e-mailem.
3. Settings → Pages: Source „Deploy from a branch“, větev `main`, složka `/docs`.
4. Settings → Actions → General → Workflow permissions: „Read and write“.
5. Actions → `update` → Run workflow. Web pak poběží na `https://VAS-UCET.github.io/koupe-zlin/`.

## Na co si dát pozor
- Detaily inzerátů (vybavení, patro, přesná poloha) se načítají postupně. Za jeden běh se zpracuje nejvýš `detail_limit` nových inzerátů, takže první dny budou údaje neúplné.
- Polohu, kterou inzerát neuvádí, skript odhadne podle obce nebo čtvrti přes OpenStreetMap. Na webu je taková vzdálenost označená znakem ≈.
- Odhad nájmu bere medián Kč/m² ze stránky najem-zlin. Pokud ta data nejsou k dispozici, použije `fallback_ppm` z config.yaml. Obě hodnoty jde na stránce přepsat.
- Pokud některý zdroj v přehledu svítí červeně, zkopírujte do `config.yaml` aktuální URL hledání přímo z prohlížeče.
