# Estrutura dos pacotes

O código-fonte fica agrupado por domínio dentro de `qobuz_dl/`:

- `api/`: autenticação, cliente, metadados e integração com outras APIs.
- `apple/`: importação e resolução de dados da Apple Music.
- `auxiliares/`: diagnóstico, atualização, fila, eventos e utilitários.
- `biblioteca/`: banco local, organização, histórico e revisão da biblioteca.
- `cli/`: comandos, argumentos e inicialização do terminal.
- `compatibilidade/`: resolução central dos imports legados.
- `configuracao/`: caminhos, perfis, padrões e configurações.
- `downloads/`: pipeline, armazenamento, arquivos e downloader.
- `letras/`: busca, tradução e gravação de letras.
- `nucleo/`: orquestração principal e exceções do programa.
- `playlists/`: importação, sincronização e leitura de playlists.
- `rede/`: HTTP, concorrência e limites de rede.
- `tags/`: metadados, qualidade e tags retroativas.
- `ui/`: interface de terminal e componentes visuais.

Na raiz de `qobuz_dl/` ficam apenas `__init__.py` e `__main__.py`. Novos
imports internos devem usar os caminhos por domínio. Imports antigos continuam
resolvidos pelo mecanismo único em `compatibilidade/imports_legados.py`, sem
arquivos-fachada espalhados pela raiz.

Os metadados de empacotamento e os arquivos que ferramentas esperam na raiz do
repositório — como `pyproject.toml`, `README.md`, `LICENSE` e `.github/` —
permanecem nos locais convencionais.
