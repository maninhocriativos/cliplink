# Changelog

## 0.4.18

- Canal de atualização passou a ler o último release do GitHub direto pela API: publicar um release com o instalador ClipLink-Setup.exe já basta para todos os apps instalados se atualizarem — a versão vem da tag e o SHA-256 vem do checksum (digest) que o GitHub fornece, sem precisar editar o update-manifest.json a cada versão. Um manifesto estático ainda pode ser usado via CLIPLINK_UPDATE_URL.

- O botão "Colar" agora cola e já analisa o link numa ação só, quando o conteúdo da área de transferência é um link válido; se não for, apenas cola.
- O formato (MP4/MP3/Imagem) e a qualidade escolhidos passam a ser lembrados entre as sessões.
- O histórico de downloads passou a guardar o link de origem: cada item recente ganha um botão "Baixar de novo" que recoloca o link e reanalisa. Links salvos antigos (sem URL) continuam só com "Abrir".
- A mensagem de conclusão virou um diálogo com "Abrir arquivo" e "Abrir pasta", em vez de só informar o caminho.
- Carrossel do Instagram: ao analisar um post com vários itens, um campo "Baixar itens do carrossel" permite escolher quais baixar por posição (ex.: 1,3 ou 2-4) ou "todos". A prévia numera cada item para orientar a escolha; a seleção vale para fotos e vídeos do carrossel.
- Fila de downloads: cole vários links (separados por espaço ou quebra de linha) e o ClipLink baixa todos em sequência, com o formato e a qualidade escolhidos. O botão mostra "Baixar lista (N)", o status indica "Baixando N de M", a fila pode ser cancelada e, ao fim, um resumo lista o que baixou e o que falhou. Links inválidos na lista são ignorados com aviso.

- Alcance ampliado para páginas sem extrator dedicado, com três padrões novos: blocos `VideoObject` em JSON-LD (`contentUrl`/`embedUrl`), chaves de player no JSON da própria página (`file`, `src`, `hls`, `videoUrl`...) e um nível de `<iframe>` de player.
- As chaves de player resolvem endpoints de streaming sem extensão (`/api/stream?id=...`), que a varredura por `.mp4`/`.m3u8` não enxergava.
- Páginas que só hospedam um iframe passam a funcionar: o embed é entregue aos extratores normais do `yt-dlp` e, se nenhum servir, ao leitor genérico. Iframes de anúncio e widget são ignorados e nada é aninhado além de um nível.
- A mídia da própria página continua tendo prioridade sobre o embed.
- Detecção de imagem ampliada no leitor genérico: além de `og:image`, agora lê `twitter:image`, `link rel="image_src"`, imagens em JSON-LD (`ImageObject`) e a maior opção de um `srcset`. Páginas de foto que usavam outra tag passam a funcionar, e uma tag de imagem que aponta para um vídeo não é mais tratada como imagem.

- A sessão do Chrome deixou de interromper o download: quando ela não pode ser lida, o ClipLink segue com o conteúdo público e avisa o motivo, em vez de abrir um erro e parar.
- A sessão do Chrome agora é verificada antes da análise/download: o ClipLink identifica se o Chrome está aberto (banco de cookies bloqueado pelo Windows), se o perfil não existe ou se os cookies estão protegidos por App-Bound Encryption (Chrome 127+) e explica exatamente o que fazer, em vez do aviso genérico "Não foi possível ler a sessão do Chrome".
- No Chrome 127 ou mais recente a leitura direta da sessão é impossível para qualquer aplicativo externo; a mensagem passa a orientar o caminho que funciona: exportar um `cookies.txt` e selecioná-lo no ClipLink.
- O `cookies.txt` escolhido fica salvo entre as sessões, o botão mostra o nome do arquivo e o seletor reabre na última pasta usada.
- Mensagens de erro do `yt-dlp` sobre cookies (cópia bloqueada, banco ausente, falha de descriptografia) passaram a ter textos distintos e acionáveis.
- Corrigidos dois textos da interface que apareciam com caracteres quebrados ("endereÃ§o nÃ£o pÃºblico", "nÃ£o existe mais").

## 0.4.17

- `Ctrl+V` agora funciona explicitamente no campo de link, com colagem sem duplicação.
- Redirecionamentos HTTP são revalidados para impedir que um link público alcance endereços locais.
- Atualizações exigem HTTPS e SHA-256 completo antes de executar o instalador; downloads temporários inválidos são removidos.
- O build agora regenera `dist\ClipLink.exe.sha256` junto com o executável.
- Adaptador dedicado para links do Kwai (`k.kwai.com/p/...`, `www.kwai.com/@usuario/video/...`): a legenda, o autor e o ID do vídeo são lidos do SSR da página, evitando o nome genérico "kwai-nuxt-pwa-pc" e impedindo que o fallback antigo capturasse MP4s de vídeos recomendados na mesma página.

## 0.4.16

- Inicialização mais rápida: Pillow agora é carregado somente quando a prévia é usada.
- Downloads usam buffers e concorrência adaptativos conforme a memória física disponível.
- Barra de progresso atualizada de forma limitada, com velocidade, tamanho e ETA sem sobrecarregar a interface.
- Interface refinada com janela centralizada, atalho Ctrl+Enter, botão Limpar e indicadores de desempenho.
- O lançador não reinstala dependências em toda abertura; ele só corrige o ambiente quando necessário.

## 0.4.15

- Ampliado o suporte para qualquer site público compatível com os extratores do `yt-dlp`.
- Adicionado fallback genérico para players HTML que expõem `og:video`, `<video>`, `<source>`, MP4 ou HLS público.
- URLs de imagem pública agora podem ser salvas quando são expostas pela própria página.
- A seleção de qualidade também escolhe entre fontes públicas encontradas no player genérico.

## 0.4.14

- Removidos da interface os nomes dos sites atendidos pelos adaptadores privados.
- Relatórios de laboratório agora ocultam a URL original e armazenam somente uma impressão digital técnica.
- Domínios privados foram ofuscados no código-fonte para não aparecerem como texto simples.

## 0.4.13

- Adicionado suporte a novos sites públicos de vídeo usando o extrator oficial e players públicos.
- Adicionada escolha da maior resolução exposta pelos players compatíveis.
- Páginas de busca agora recebem uma orientação clara para colar o link individual do vídeo.

## 0.4.12

- Adicionado fallback por `cookies.txt` para contornar o bloqueio DPAPI/App-Bound das versões atuais do Chrome.
- A mensagem de erro agora orienta a exportação da sessão quando a leitura automática não é possível.
- O arquivo de cookies é usado apenas durante a análise/download e não é incluído nos relatórios.

## 0.4.11

- Adicionada opção explícita para usar a sessão local do Chrome ao analisar posts do Instagram.
- A sessão fica desativada por padrão, é usada apenas durante a operação e nunca é gravada no relatório.
- Falhas de leitura do banco de cookies agora orientam o usuário a fechar o Chrome e tentar novamente.

## 0.4.10

- Corrigida a altura fixa da área de prévia, que cortava as imagens carregadas antes do download.
- A prévia agora preserva a proporção original e exibe imagens verticais completas.
- Downloads de fotos do Instagram agora priorizam a URL original em alta resolução, em vez das miniaturas redimensionadas.

## 0.4.9

- Corrigido o suporte a posts de imagens públicos do Instagram.
- Carrosséis do Instagram agora são analisados item a item, incluindo imagens e vídeos mistos.
- Adicionada prévia antecipada após a análise do link, navegação entre itens e frame inicial para vídeos quando o FFmpeg está disponível; após o download, a prévia é atualizada para o arquivo local.
- Adicionado suporte ao Pillow no runtime desktop para renderizar miniaturas locais.

## 0.4.8

- O botão da área Aplicações / Atualizações agora consulta o canal e instala automaticamente a versão mais recente sobre a instalação atual.
- A atualização mantém a pasta do D e reabre o mesmo executável após concluir.

## 0.4.7

- Pasta de destino escolhida pelo usuário salva e reutilizada entre as aberturas.
- Seletor de qualidade ampliado e ajustado às resoluções encontradas no vídeo.
- Suporte de interface e runtime reforçado para YouTube, TikTok e Instagram.
- FFmpeg e Node.js incluídos no pacote Windows para melhorar formatos de alta resolução e compatibilidade.

- Dados de execucao, historico, relatorios, logs, downloads padrao e atualizacoes ficam na pasta `data` ao lado do executavel instalado no D:.
- Caches de build do Python, PyInstaller, pip, NuGet e WiX ficam no projeto no D:.

## 0.4.6 — 14/10/2026

- Ativada a rota móvel/API suportada pelo `yt-dlp` para o TikTok, com fallback automático para a rota web.
- O identificador temporário usado nessa rota não contém nem armazena credenciais, cookies ou contas.
- Instalador atualizado para reaproveitar a instalação existente e regravar atalhos da Área de Trabalho, Menu Iniciar e barra de tarefas no mesmo `ClipLink.exe`.
- Versão centralizada em um único arquivo para evitar que instalador, executável e documentação saiam divergentes.

## 0.4.5 — 13/10/2026

- Evidências baixadas no Modo Laboratório agora são anexadas ao relatório local.
- Cada imagem ou vídeo recebe caminho, tamanho, data e hash SHA-256 para comprovação de integridade.

## 0.4.4 — 13/10/2026

- Adicionado Modo Laboratório para análise de links reais.
- Relatórios locais mostram disponibilidade, formatos, codecs, resolução, tamanho estimado e motivo de falhas.
- Nenhuma credencial, cookie ou senha é coletada ou armazenada pelo modo Laboratório.

## 0.4.3 — 13/10/2026

- Removido o bloqueio preventivo baseado no campo de disponibilidade privada/paga informado pelo site.
- O usuário pode tentar um link ao qual já tenha acesso autorizado; o ClipLink não coleta credenciais nem contorna login, assinatura ou DRM.

## 0.4.2 — 13/10/2026

- Removido o limite artificial de 1 GB por arquivo.
- Permitidas transmissões públicas ao vivo compatíveis.
- Aumentadas as tentativas de rede para reduzir falhas temporárias.
- Adicionado registro de inicialização em `%LOCALAPPDATA%\ClipLink\startup.log` quando o executável não consegue carregar a interface.
- Mantidos os bloqueios de DRM, login, conteúdo privado e assinatura.

## 0.4.1 — 13/10/2026

- Interface atualizada para mostrar suporte a vídeos, stories e imagens.
- Tipo de conteúdo identificado após a análise do link.
- Formato ```Imagem``` e orientação sobre preservação da extensão original visíveis na tela.

## 0.4.0 — 13/10/2026

- Atualização do mesmo ClipLink.exe, sem criar um aplicativo separado.
- Suporte a imagens na extensão original e identificação automática de links de imagem.
- Suporte a stories públicos compatíveis com o motor yt-dlp.
- Novo modo de formato `Imagem` na tela de download.

## 0.3.0 — 13/10/2026

- Reforçada a validação de URLs HTTP/HTTPS públicas.
- Rejeitados caracteres de controle em links colados.
- Durações inválidas agora são tratadas como indisponíveis.
- Arquivos `.part` e `.ytdl` da tentativa atual são limpos após falhas ou cancelamentos.
- O caminho final do download é confinado à pasta escolhida pelo usuário.
- Build Windows compatível com `py`, `python` ou um `.venv` existente.
- Build exige Python 3.10+ e usa PyInstaller 6.22.3.
- Dependências de runtime limitadas à faixa suportada e sem pré-lançamentos no fluxo normal.
- `yt-dlp` fixado na versão homologada 2026.8.19 para builds reproduzíveis.
- Suíte de regressão ampliada para 18 testes.
- Executável Windows gerado em `dist/ClipLink.exe`.
- Script `package_release.ps1` adicionado para montar uma distribuição limpa com checksum.
- Instalador tradicional `installer/ClipLink-Setup.exe` adicionado, com escolha de pasta, atalhos e desinstalação.

### Limitações conhecidas

- FFmpeg ainda precisa ser colocado em `tools/ffmpeg.exe` para habilitar MP3 e algumas combinações de áudio/vídeo.
- Node.js 22+ em `tools/node.exe` melhora a compatibilidade com alguns extratores.
- O executável ainda não possui assinatura digital de código.
