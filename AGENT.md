# Guia do repositório pessoal de extensões

Este documento registra a arquitetura usada por `src/en/hiperdex` e as regras obrigatórias para novas extensões. Ele complementa `AGENTS.md` e `CONTRIBUTING.md`; em caso de divergência, esses dois arquivos prevalecem.

## 1. Visão geral

- Repositório: `https://github.com/code-by-alef/minhas-extensoes`
- Código-fonte: branch `main`.
- Distribuição compilada: branch `repo`, atualizada automaticamente pelo GitHub Actions.
- URL para Mihon e clientes compatíveis:
  `https://raw.githubusercontent.com/code-by-alef/minhas-extensoes/repo/index.min.json`
- A raiz da branch `repo` também contém `index.json`, `index.pb` e `repo.json`.
- Artefatos publicados: `apk/`, `icon/`, `jar/` e `android-chrome-192x192.png`.

## 2. Pipeline que não deve ser quebrado

### `personal-extensions.txt`

Lista explicitamente os módulos ativos, um caminho por linha, por exemplo:

```text
src/en/hiperdex
```

O workflow compila somente os caminhos dessa lista. Toda extensão nova precisa ser registrada aqui antes do commit.

### `.github/workflows/build-personal-repo.yml`

Executa em push na `main` e por execução manual. O workflow:

1. Lê e valida os caminhos de `personal-extensions.txt`.
2. Executa `assembleRelease` somente para esses módulos.
3. Assina APK e JAR usando os Secrets `SIGNING_KEY`, `ALIAS`, `KEY_STORE_PASSWORD` e `KEY_PASSWORD`.
4. Instala o runtime Python `protobuf`.
5. Executa o publicador, verifica os artefatos obrigatórios e publica a branch `repo`.

### `.github/scripts/publish-personal-repo.py`

- Extrai o SHA-256 do certificado com `apksigner verify --print-certs`, aceitando saídas `Signer #1` e `V2 Signer`.
- Exige o mesmo certificado em todos os APKs e grava o hash em hexadecimal minúsculo.
- Copia APK, JAR e ícones para suas pastas de distribuição.
- Extrai o ícone de 96 px da extensão e o PNG de 192 px usado pelo repositório.
- Atualiza `repo.json`, incluindo `index_v2` e `meta.signingKeyFingerprint`.
- Mantém o catálogo legado em `index.min.json`.
- Gera `index.json` e `index.pb` com o esquema oficial de `.github/scripts/index.proto` e `.github/scripts/index_pb2.py`.
- Serializa o protobuf deterministicamente e o compacta com gzip (`mtime = 0`).
- Usa URLs absolutas para APK, JAR e ícones; não converte esses campos para caminhos relativos.

## 3. Regras obrigatórias para criar ou atualizar extensões

### A. Pesquisar antes de implementar

1. Leia `AGENTS.md` e `CONTRIBUTING.md` integralmente antes de alterar código.
2. Pesquise a fonte e o domínio em `src/` e `lib-multisrc/`.
3. Reutilize um módulo ou tema existente quando possível.
4. Não altere um tema compartilhado para uma peculiaridade de um único site; sobrescreva o comportamento no módulo dedicado.

### B. Estrutura, classe e metadados atuais

- Use `ext-bootstrap.py` para criar a estrutura sempre que possível.
- O módulo fica em `src/<lang>/<slug>` e usa `build.gradle.kts`.
- A configuração segue este padrão atual:

```kotlin
keiyoushi {
    name = "Example"
    versionCode = 1
    contentWarning = ContentWarning.SAFE
    libVersion = "1.6"
    // theme = "example" // somente quando houver tema adequado

    source {
        lang = "en"
        baseUrl = "https://example.com"
    }
}
```

- A classe usa `@Source` e estende `KeiSource`, diretamente ou por um tema compatível.
- `name`, `lang`, `id` e `baseUrl` são injetados pelo KSP. Não os declare nem os sobrescreva manualmente na classe.
- Não use os campos antigos `extName`, `extClass`, `extVersionCode` ou `isNsfw`. Use `name`, `versionCode` e `contentWarning` no DSL atual.
- Não use `SourceFactory`; declare blocos `source {}` adicionais quando necessário.
- O manifest é gerado pelo build. Não crie um `AndroidManifest.xml` manual; declare deeplinks com `deeplink {}` no Gradle.
- Use URLs sem barra final em `baseUrl`.
- Forneça ícones PNG quadrados com cantos arredondados nas densidades usadas pelo módulo. Em especial:
  - `res/mipmap-xhdpi/ic_launcher.png`: 96×96, usado no catálogo da extensão.
  - `res/mipmap-xxxhdpi/ic_launcher.png`: 192×192, usado também para o ícone raiz do repositório.
- Não envie `web_hi_res_512.png`.

### C. Domínio, seletores e comportamento

Valide no site real, não apenas por analogia com outro tema:

- `baseUrl` e eventuais mirrors;
- populares e paginação;
- recentes;
- busca e filtros usados;
- detalhes da obra;
- lista de capítulos e datas;
- páginas e URLs das imagens.

Confira seletores no DOM e endpoints nas requisições Fetch/XHR quando aplicável. Use os helpers atuais de `keiyoushi.network` e `keiyoushi.utils`.

Ao modificar uma extensão existente, incremente `versionCode` em seu `build.gradle.kts`. Se alterar um tema compartilhado, incremente também seu `baseVersionCode`. Preserve `id` e `pkgName` quando a identidade da fonte não mudou.

### D. Compilação e lint locais obrigatórios

Compile cada módulo alterado e corrija todos os erros antes do commit:

```bat
gradlew.bat :src:<lang>:<slug>:assembleRelease
```

Também execute o lint de cada módulo Android alterado:

```bat
gradlew.bat :src:<lang>:<slug>:lintRelease
```

Se um tema ou biblioteca compartilhada for alterado, execute o lint diretamente nesse módulo também. Não basta compilar uma extensão dependente.

### E. Registro e higiene Git

1. Adicione `src/<lang>/<slug>` a `personal-extensions.txt`.
2. Remova scripts de inspeção, downloads, HTML, JSON de teste e demais temporários.
3. Nunca commite `.jks`, `keystore.properties`, `local.properties`, `signingkey.jks`, APKs/JARs locais ou credenciais.
4. Não commite diretórios `build/`, `repo/`, `apk/` ou `__pycache__/`.
5. Revise `git status`, `git diff --check` e o diff staged antes do commit.

## 4. Checklist final

- Fonte/tema existente pesquisado.
- DSL e classe compatíveis com `KeiSource` e KSP.
- Domínio e fluxos reais validados.
- `versionCode` incrementado quando necessário.
- Ícones nas dimensões corretas.
- `assembleRelease` e `lintRelease` aprovados.
- Caminho registrado em `personal-extensions.txt`.
- Temporários e segredos fora do commit.
- Push na `main` seguido da confirmação do workflow e dos artefatos na branch `repo`.

## 5. Automação determinística por URL

Nenhuma etapa usa tokens ou APIs de IA. A automação somente cria módulos novos quando reconhece um tema compatível de `lib-multisrc`; sites totalmente customizados ficam de fora de `personal-extensions.txt` e geram `scripts/last_custom_site.txt` para implementação manual seguindo este guia.

### Painel Web no Windows

1. Dê um duplo clique em `abrir-painel.bat` na raiz do repositório.
2. O script inicia `scripts/web_panel.py` e abre `http://127.0.0.1:8080` no navegador padrão.
3. Cole uma ou várias URLs, escolha idioma/NSFW e mantenha ou desmarque o commit/push automático.
4. Acompanhe os logs de detecção, Gradle e Git. As extensões ativas podem ser removidas da lista sem apagar seu código-fonte.
5. Feche o terminal do painel para encerrar o servidor local.

### GitHub Actions no celular ou navegador

1. Abra **Actions → Add site by URL → Run workflow**.
2. Informe uma URL ou várias separadas por vírgula e, se necessário, ajuste idioma e NSFW.
3. O workflow instala Python, `requests`, `beautifulsoup4` e `pillow`, executa o mesmo motor do painel e compila os módulos encontrados.
4. Se houver alterações em `src/` ou `personal-extensions.txt`, o workflow faz commit/push na `main`. Em seguida, `build-personal-repo.yml` publica automaticamente os APKs/JARs assinados na branch `repo`.

### Linha de comando

```bat
python scripts\auto_add_site.py --url "https://exemplo.com" --lang auto --nsfw auto
```

Use `--dry-run` para inspecionar catálogo, idioma e tema sem criar arquivos, alterar a lista ou executar o build. Para vários sites, separe as URLs por vírgula. Novos módulos que falharem no build são removidos; módulos existentes só entram na lista após compilação bem-sucedida.
