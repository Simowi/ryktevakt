# Ryktevakt
Følger omtalen av spillere som kobles til Arsenal. Første spiller er Antonio Nusa.

- `config.json`: Spillere, kilder og hvem som regnes som betrodd.
- `collect.py`: Henter omtale hver tredje time via GitHub Actions.
- `index.html`: Nettsiden.
- `data/`: Titler, lenker og tidspunkter. Ingen artikkeltekst lagres.

Krever hemmeligheten `YOUTUBE_API_KEY` i GitHub. Uten den hentes alt unntatt YouTube.
