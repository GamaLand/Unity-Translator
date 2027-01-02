# Guia de uso do UnityTranslator

## Área de trabalho

A barra lateral agrupa preparação, tradução/revisão e entrega. Arraste os divisores para ajustar a lista e os editores identificados de origem/tradução. Embaixo, alterne entre **Comparação de textos** e **Referências e verificações**; os avisos continuam visíveis. **Ferramentas do registro** contém histórico, novos candidatos, plurais e remoção do rascunho. **Ações em lote** contém operações de página/filtro/projeto com suas prévias e confirmações. Salvar e aprovar continuam sendo etapas separadas. Os formulários rolam em janelas menores (mínimo 900 × 740).

## Contexto de diálogo verificado

A preparação do piloto mostra a etapa de registros ou contexto antes das solicitações ao modelo. Projetos grandes podem precisar de uma verificação inicial do contexto. Cancelar interrompe a preparação com segurança; o fechamento aguarda a limpeza. Retome o piloto salvo com Continuar, sem recriar o projeto.

Nos ajustes avançados do modelo, **Usar falas vizinhas verificadas** é opcional e vem desativado. Segmentos Ren’Py compatíveis mostram a ordem de origem e fornecem até duas falas anteriores e posteriores. Escolhas, condições, saltos, chamadas, sintaxe desconhecida e limites de arquivos interrompem a janela; modelos de tradução só ligam falas do mesmo bloco. Tabelas de termos Unity e fontes sem ordem comprovada continuam isoladas. A revisão mostra referências que podem diminuir conforme o limite da solicitação. Mudar o modo exige um piloto revisado correspondente. Tarefas, traduções, rascunhos e aprovações existentes são preservados; maior naturalidade não é garantida.

## Instalação e idioma

No Windows x64, extraia **todo** o ZIP do aplicativo em uma pasta separada e abra
`UnityTranslator.exe`. O pacote pronto não exige Python. Para executar pelo código-fonte:

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

O idioma padrão é inglês. O menu **Language**, ao lado de **Help**, oferece oito idiomas.
A escolha entra em vigor ao reabrir o aplicativo e não altera os idiomas de origem e
destino do projeto.

## Tradução

1. **Projeto:** selecione a pasta do jogo, uma pasta separada para o projeto e os códigos
   dos idiomas. Abra um projeto existente para continuar de onde parou.
2. **Textos:** verifique a compatibilidade, escolha uma fonte compatível e extraia os textos.
   O suporte à extração é verificado separadamente do suporte à instalação.
3. **Modelo:** inicie o LM Studio ou llama-server e carregue o modelo por conta própria.
   Informe o endereço local e o identificador do modelo e teste a conexão.
   O teste mostra o tempo decorrido e a velocidade da resposta e pode ser cancelado.
4. **Glossário:** adicione, se desejar, nomes preservados, termos preferidos e regras de estilo.
5. **Traduzir:** execute e revise primeiro um piloto representativo; depois inicie o lote.
   Escolha de 1 a 36 solicitações paralelas conforme o servidor. Minimizar a janela não
   interrompe a tradução. Pausar espera as solicitações em andamento; cancelar interrompe
   as tarefas do cliente.
   Fechar o aplicativo ou abrir outro projeto pausa a tarefa em andamento; retome-a
   explicitamente. Se o servidor do modelo continuar indisponível, a tarefa é pausada
   sem gastar as tentativas dos registros.
   Marcadores `%d`, `%s` ou `%(name)s` em textos de interface do Ren'Py e tags de texto
   personalizadas em pares, como `{shake}…{/shake}`, devem ser mantidos sem alteração;
   projetos antigos ativam estas verificações ao extrair novamente com
   `--format-rules renpy-text-v3`.
   Tags personalizadas autofechadas que o jogo registra, como `{energy=-5}`, também
   devem ser mantidas sem alteração. Projetos novos as verificam; projetos antigos
   ativam esta verificação com `--format-rules renpy-text-v4` ou com
   **Atualizar as regras de texto do Ren'Py para renpy-text-v4 nesta extração**
   em **Textos**.
   Se houver tarefas de tradução inacabadas, o programa as lista e só as cancela se você
   concordar, junto com a extração salva. Durante a extração, **Textos** mostra a etapa
   atual (leitura, verificação, comparação, gravação) e seu progresso.
   Após esta atualização, uma tarefa em lote precisa de um novo piloto revisado.
6. **Revisão:** compare, edite, salve e aprove. Salvar um rascunho não é aprová-lo.
   A aprovação por página inclui apenas os registros aptos selecionados. Para aprovar
   todas as traduções, confirme primeiro a quantidade e os avisos; depois digite exatamente
   a frase exibida e pressione o botão final. É possível cancelar nas duas etapas.
   Rascunhos e erros de formato ficam de fora; mudanças na lista impedem aprovação parcial.

Novas extrações de Ren'Py também leem falantes escritos como `mc.name "…"`, `girls[0] "…"` ou `e"…"`, e linhas `call … from` ou `label` com espaços extras. Projetos existentes mantêm sua leitura anterior até que você extraia novamente; identidades de registros, traduções e aprovações existentes são mantidas.

**Glossário** > **Marcadores de controle fixos** protege literais que o código de um jogo testa no texto exibido, como uma escolha de menu terminando em ` (disabled)`. **Encontrar candidatos em fontes verificadas** lista-os com evidências de código sem executar o jogo; verifique cada linha e depois salve. O modelo não pode alterar, mover, remover ou adicionar um marcador salvo, e tais traduções não podem ser aprovadas ou exportadas. Salvar marcadores requer um novo piloto revisado.

**Glossário** > **Tags apenas de apresentação** lista as tags de texto personalizadas do Ren'Py de um jogo que apenas alteram a cor ou o tamanho do texto, como uma linha de requisito vermelha sob uma escolha de menu. Outras tags personalizadas adicionam uma dica de revisão, pois uma tag pode alterar as palavras que ela envolve. **Localizar tags personalizadas nas fontes** conta as tags personalizadas nos registros do projeto sem executar o jogo; mantenha apenas as tags que nunca alteram as palavras e salve. As tags salvas permanecem protegidas e verificadas; apenas a dica de revisão delas não será mais exibida para novas traduções.

Em **Glossário** > **Terminologia**, **Aplica-se a** limita um termo a todo o texto, a **Interface e menus**, a **Rótulos de interface (texto inteiro)** (todo o texto visível deve ser o termo, então Save corresponde a um botão Save, mas não à opção Save money) ou a **Diálogo e narração**. Um termo fora do seu escopo não é enviado ao modelo nem apontado como termo do glossário ausente. **Aplicar modelo…** oferece um glossário e um estilo iniciais para o par de idiomas do projeto, como **Visual novel adulta em turco** de inglês para turco. A prévia lista os termos a adicionar, os conflitos com suas entradas (as suas são sempre mantidas) e os textos de estilo, e conta os registros que serão marcados como afetados. Ela também mostra quanto espaço cada texto de estilo deixa em uma solicitação com as configurações do seu último trabalho e avisa quando registros longos podem falhar. Aplicar cria novas versões do glossário e do estilo, editáveis como qualquer outra; **Restaurar o glossário/estilo anterior** seleciona novamente as versões anteriores à última aplicação e lista o que muda; salvar ou restaurar outro glossário ou estilo encerra essa opção. Um glossário com termos limitados exige esta versão ou uma posterior.

Quando registros pendentes repetem o texto uns dos outros, **Iniciar tradução em lote** pode enviar um registro por grupo de repetição para o modelo. Quando todos os registros na fila terminarem, os outros receberão sua tradução sem avisos como um candidato de memória de tradução não aprovado; uma tarefa cancelada não oferece nada. **Reutilizar memória de tradução** também pode combinar linhas iguais do Ren'Py por locutor entre declarações. Velocidade e tempo restante usam o tempo real decorrido.

## Backup, instalação e compartilhamento

Exporte JSON ou faça um backup dos dados. Feche o jogo antes de preparar o plano de
instalação. Confira os novos arquivos e aprove a instalação separadamente. Abra o jogo
você mesmo para verificar caracteres, disposição e significado. A integração é experimental.

Remova os arquivos adicionados pelo projeto que os instalou. Não sobrescreva nem apague
`winhttp.dll`/`doorstop_config.ini` sem verificar a propriedade, e não redefina o inventário
original. Consulte o [guia de desenvolvimento](../docs/installation.md).

O destinatário de um ZIP compartilhável usa `Kur.cmd` para selecionar a pasta da versão
correspondente do jogo e `Kaldir.cmd` para remover apenas os arquivos próprios sem alterações.
Ele não precisa do modelo nem do UnityTranslator. Preserve as licenças e fontes incluídas.
Nem todo jogo Unity é compatível; verificações automáticas não garantem qualidade.
Alguns diagnósticos técnicos mantêm o idioma original.


Os idiomas de origem e destino do jogo são independentes do idioma da interface. Use ja para japonês, it para italiano ou pt-BR para português brasileiro; outros códigos também podem ser digitados. O idioma de origem deve existir no jogo. Colunas ausentes ou ambíguas são rejeitadas. O modelo deve oferecer suporte ao par. Os idiomas, aprovações e estilos dos projetos existentes são preservados; revise regras antigas específicas de um idioma. Confira fontes, layout RTL e plurais com um patch pequeno antes de compartilhar. O inglês também pode ser o idioma de destino.

## Krypta FM

Para a versão compatível de Krypta FM, escolha origem `en` e destino `tr`. O perfil 2 abrange 449 campos em 34 TextAssets e uma grade do diário; duas fontes e outros textos de interface ou imagens ficam de fora. Identidades e aprovações são preservadas.

Após revisar e aprovar, feche o jogo e confira em «Aplicar ao jogo» o plano dos dois arquivos novos: `winhttp.dll` e `doorstop_config.ini`. O runtime experimental fica no projeto separado; arquivos originais não são substituídos. Remova os acréscimos pelo mesmo projeto. A exportação de textos não é um instalador; ZIPs de instalação também aceitam a versão Krypta en→tr correspondente. O destinatário executa Install.cmd, revisa o plano e digita INSTALL; Uninstall.cmd remove apenas os acréscimos próprios sem alterações. A combinação portátil tem testes sintéticos; seu teste específico no jogo continua pendente. Foram observados início/menu, opções, entrada no jogo, pausa e legendas. Outras telas, troca de idioma e layout exigem revisão manual; um rótulo longo pode se sobrepor à explicação.

Nas configurações avançadas do modelo, "Raciocínio do modelo" controla a etapa de pensamento do modelo. "Padrão do servidor" mantém o comportamento do servidor. "Orçamento adaptativo (llama.cpp)" permite que o modelo pense proporcionalmente a cada registro: textos curtos de interface recebem um orçamento de pensamento pequeno, enquanto textos longos e diálogos vizinhos verificados recebem mais. Isso pode tornar os trabalhos muito mais rápidos sem desligar o raciocínio. "Desligado" desativa o pensamento para LM Studio e llama.cpp e pode diminuir a qualidade de textos dependentes de contexto. O suporte depende do modelo e servidor carregados; uma opção não suportada pode interromper o trabalho. O relatório piloto mostra quanto o modelo raciocinou. Alterar esta configuração exige um piloto revisado correspondente.

## Tradução Ren'Py

Em Textos, escolha o motor e examine o jogo. Um arquivo
`game/tl/<idioma>/*.rpy` lê toda a pasta do idioma. `.rpy` originais, `_ren.py`
verificados e RPA-3.0 com fontes são conferidos por contratos de comportamento
comparados com Ren'Py 8.1.2 e 8.3.6; a versão sozinha não garante suporte.
Conjuntos grandes e contêineres sem sobreposição são aceitos; caminhos ou nomes
base de fontes coincidentes são recusados. São cobertos diálogos de uma linha com
atributos de personagem e temporários `@`, `nointeract`, chaves explícitas `_()` e
textos de menus. O diálogo do menu deve preceder as opções e não pode se misturar
com títulos. Grupos voice/nvl, diálogos multilinha, texto dinâmico, scripts apenas
compilados e textos em imagens continuam excluídos. Confira as exclusões informadas.
A extração não executa código do jogo. Exportações grandes podem conter arquivos
numerados; mantenha toda a árvore exportada junta.

Os ZIPs de instalação exigem o Ren'Py `8.1.2.23090503` (formato 3) ou uma família de execução correspondente (formato 4, abaixo); metadados privados de repositórios, ferramentas de IA ou credenciais bloqueiam o pacote da cópia.

Use o modelo, piloto, rascunhos e revisão humana existentes. Traduções antigas dos
modelos ficam somente para leitura no histórico. Após aprovar, informe um identificador
Ren'Py de destino, como `turkish`; o código do idioma não é convertido automaticamente.
Conclua ou descarte os rascunhos. A exportação nativa prepara arquivos no projeto;
traduções aprovadas conflitantes de uma chave global bloqueiam a exportação.

**Criar ZIP de instalação Ren'Py** empacota traduções aprovadas para a versão correspondente com um EXE na raiz. Extraia o ZIP fora do jogo e execute `Install.cmd`. Escolha uma vez a pasta original, revise o plano e digite `INSTALL`. O jogo não é copiado e arquivos existentes não são substituídos; conflitos interrompem a instalação. Só traduções, `Play-Translated.cmd` e pequenos recibos são adicionados. Não é preciso backup dos originais.

Versões diferentes da 8.1.2 só recebem um ZIP de formato 4 quando o motor Ren'Py corresponde a uma família de execução incluída; a página Exportar mostra a família e o status da evidência antes de criar o ZIP. As famílias atuais têm apenas evidência estática, então a instalação é um piloto em uma cópia completa da pasta do jogo: revise primeiro com `Install.cmd -GameFolder "<cópia>" -ReviewOnly` (nada é gravado e nenhum seletor de pasta abre), depois execute `Install-Pilot.cmd`, escolha a cópia e digite `PILOT`. Mantenha o jogo original intacto. Quando as verificações do motor coincidem e nenhum script do jogo entra em conflito com ele nem define o próprio idioma padrão ou fixo, o ZIP também adiciona um pequeno seletor de idioma fixo: no jogo, Alt+L alterna entre o idioma original não traduzido do roteiro e a tradução (não outra tradução incluída no jogo), e o Ren'Py lembra a escolha nas execuções normais. Alt+L se baseia apenas no código-fonte do motor e ainda não foi testado em um jogo em execução. `Play-Translated.cmd` seleciona a tradução novamente sempre que o Ren'Py reinicia o jogo (início, volta ao menu principal, fim do jogo), após cada carregamento e em replays; não há um iniciador do idioma original. Antes de `Remove.cmd`, volte ao original com Alt+L e feche o jogo. `Remove.cmd -GameFolder "<cópia>" -ReviewOnly` mostra o plano de remoção sem gravar nada; apague apenas os arquivos `.rpyc` que ele listar em `unowned_compiled_sidecars`, incluindo `game/unitytranslator_language_selector.rpyc`. Enquanto arquivos modificados ou desconhecidos ficarem na pasta da tradução, a remoção mantém o seletor para que Alt+L continue funcionando; execute `Remove.cmd` de novo depois que eles saírem. Se a página Exportar disser que nenhum seletor foi adicionado, as execuções normais dessa cópia mantêm a tradução até que `Remove.cmd` remova o patch; se disser que o jogo fixa um idioma, as execuções normais podem usar o idioma do jogo, e `Play-Translated.cmd` continua selecionando a tradução. Outras versões são recusadas com o motivo.

`Play-Translated.cmd` na pasta do jogo seleciona o idioma traduzido. Os dados salvos normais são usados. Jogar pode alterar saves, caches, logs e bytecode; remover não restaura progresso anterior.

Guarde o ZIP para `Remove.cmd`. Feche o jogo e escolha a mesma pasta. Só adições próprias sem alterações são removidas; arquivos modificados/vinculados/desconhecidos e recibos permanecem. Se forem gerados `.rpyc` da tradução ou do seletor de idioma, a remoção para antes de apagar qualquer arquivo e os indica: revise/remova manualmente apenas esses arquivos e tente novamente. Não apague outros `.rpyc` do jogo. ZIPs antigos mantêm a cópia completa.

Após uma atualização do jogo ou do AIO, um ZIP existente deixa de corresponder: volte ao original com Alt+L se o ZIP o adicionou e feche o jogo, remova o patch antigo com o próprio `Remove.cmd`, atualize o jogo, extraia e revise novamente e então exporte e instale um ZIP novo; as verificações do destinatário recusam um jogo alterado (o formato 4 compara os hashes de entrada do jogo vinculados ao ZIP; o formato 3, o inventário da versão).

Se você extrair novamente após uma atualização e arquivos de script lidos antes estiverem ausentes ou não puderem ser lidos, o programa não salva nada, lista os arquivos e pergunta. A pergunta conta todos os registros que sairiam da lista ativa, incluindo linhas de outros arquivos que não podem mais ser identificadas com segurança; as traduções permanecem no projeto e voltam quando o texto puder ser lido novamente. Um piloto revisado continua válido enquanto no máximo 5% dos registros forem novos ou tiverem mudado; a nota da tarefa em lote mostra quantos. Uma tarefa que usa diálogo vizinho verificado e foi preparada antes da atualização não pode ser retomada: cancele-a e inicie uma nova tarefa em lote; as traduções concluídas são mantidas. As outras tarefas podem ser retomadas e ignoram os registros cuja origem mudou. Se faltar o arquivo ou pacote ao qual o projeto foi vinculado primeiro (o primeiro por nome na primeira extração), a extração é recusada até que ele volte.

CLI: `export-renpy-zip --game ... --project ... --language turkish`.

Na página Exportar, **Verificar fontes do jogo** lista os caracteres das traduções atuais e as letras usuais do idioma de destino que faltam nos arquivos de fonte da pasta do jogo e de seus arquivos compactados, e as linhas de script em que esses arquivos são nomeados; apenas lê arquivos e não sabe quais fontes o jogo usa. A substituição de fontes ainda não é suportada; revise no jogo as fontes, o layout e outras cenas.

Se o relatório do piloto ainda mostrar um trabalho em andamento, atualize-o após a parada. Um piloto cancelado pode ser avaliado se toda a amostra necessária foi tentada e existem resultados concluídos. A avaliação libera o trabalho completo com as mesmas configurações e fontes; não aprova traduções.

Após avaliar o piloto, alterações salvas de glossário/estilo passam a valer para novas solicitações sem outro piloto. As solicitações em andamento mantêm as regras originais; as traduções existentes não mudam. Revise os registros afetados e solicite explicitamente nova tradução se necessário. Usar configurações do piloto avaliado restaura modelo e geração, mantendo o glossário/estilo atual.

Em Revisão, Retraduzir os registros desta página envia até 200 registros da página filtrada visível à fila compartilhada com o modelo atual e o glossário/estilo salvo. É necessário um piloto avaliado com as mesmas configurações. Rascunhos e registros em processamento são excluídos. O texto aprovado continua selecionado; os novos candidatos aparecem no histórico. A aba Traduzir mostra o progresso.

Em Revisão, **Ações em lote** permite aprovar traduções não vazias exatamente idênticas à origem ou retornar traduções vazias para Pendente. Abrange todas as páginas dos filtros atuais, com contagem e exemplos antes de confirmar. Limpe os filtros para abranger todo o projeto. Rascunhos, registros em fila/em processamento e aprovações existentes são excluídos. Uma cópia pode ser uma frase não traduzida: aprovar é sua decisão explícita. Retornar vazios preserva o histórico e não envia solicitações ao modelo; depois inicie um trabalho em Traduzir com o piloto revisado habitual.

Ao retornar traduções vazias para Pendente, entradas de trabalhos pausados são permitidas. A prévia mostra a contagem; ao retomar, as entradas antigas serão ignoradas porque a versão do registro muda. O histórico é preservado. Outras entradas em fila/em processamento ainda bloqueiam a ação; correspondências excluídas são diferenciadas da ausência de correspondências.

**Ações em lote** > **Reutilizar memória de tradução** oferece a tradução aprovada de um registro para outros registros com exatamente o mesmo texto de origem, regras de texto, categoria, contexto e vizinhos de diálogo. Isso abrange todo o projeto, não apenas as páginas filtradas. Opcionalmente, também reutiliza traduções de modelo não aprovadas e sem avisos feitas com as configurações atuais do modelo e glossário/estilo, e adiciona candidatos apenas de histórico a registros que já possuem uma tradução não aprovada. A prévia conta novos candidatos, conflitos (fontes com traduções diferentes; nada é reutilizado para eles) e registros ignorados antes de você confirmar. Os candidatos nunca são aprovados e nunca substituem uma aprovação, um rascunho ou uma tradução atual; revisão e histórico os rotulam como **Memória de tradução** com seu registro de origem. Textos de origem iguais podem precisar de uma tradução diferente, portanto revise cada um.

**Ações em lote** > **Executar revisor local** é opcional e só é executado quando você confirma. Inicie seu servidor local e carregue o modelo você mesmo primeiro; o aplicativo nunca inicia ou baixa um, e para com uma mensagem se o servidor não puder ser alcançado. Ele envia cada tradução atual que corresponda aos filtros e ainda não tenha sido revisada com as mesmas configurações, em partes de 500, para o modelo selecionado em **Modelo**, que pode apenas adicionar códigos de problema (sentido, omissão, adição, terminologia, tom, gramática) e uma nota curta. Revisão e histórico os mostram como **Revisor local** com o modelo que os produziu. Eles nunca alteram texto, status, verificações ou aprovações, e permanecem com o texto revisado: após uma edição, eles não se aplicam mais. **Pausar revisão local** aguarda as solicitações ativas; **Retomar revisão local** continua os mesmos registros com o mesmo modelo. **Cancelar revisão local**, fechar o projeto ou o aplicativo, ou uma parada do servidor mantêm as revisões concluídas; executar o revisor novamente com os mesmos filtros e configurações continua de onde parou. Enquanto ele é executado, trabalhos de tradução e outras solicitações ao modelo aguardam; pause-o para executá-los. Sugestões do modelo podem estar erradas; sua revisão decide.

Os filtros de revisão também podem restringir a lista por prefixo de caminho de arquivo, prefixo de chave de registro (por exemplo, `dialogue/start`), locutor exato (`narrator` para narração), origem da tradução e resultado do revisor local. **Ações em lote** > **Aprovar traduções filtradas** aprova as traduções atuais de cada registro que corresponda a esses filtros, em todas as páginas. Registros marcados como Precisa de revisão e registros com códigos do revisor local são excluídos, a menos que você os inclua no primeiro diálogo; rascunhos, registros na fila, problemas de formato ou de marcador de controle e aprovações existentes são sempre excluídos. A prévia mostra os filtros, contagens, motivos de exclusão e exemplos; confirme que os verificou e, em seguida, digite a frase exibida. Se a seleção mudar antes de você confirmar, nada será aprovado e você abre a prévia novamente. O projeto registra quais traduções cada uma dessas aprovações abrangeu. Não há desfazer em lote, portanto, verifique os filtros e os exemplos primeiro.
