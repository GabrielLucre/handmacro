# HandMacro

Controle o Hyprland pela webcam, reclinado na cadeira: gestos de mão disparam ações, e o cursor
pode ser movido pelo nariz ou pela ponta do dedo. Tudo roda localmente (MediaPipe na CPU).

## Atalhos

| Atalho | Ação |
|---|---|
| `SUPER ALT H` | liga/desliga os **gestos de mão** |
| `SUPER ALT M` | liga/desliga o **mouse pelo dedo** |
| `SUPER ALT N` | liga/desliga o **ponteiro pelo nariz** |
| `SUPER ALT P` | mostra/esconde o **preview ao vivo** (canto inferior direito) |
| `SUPER ALT C` | leva o cursor para o centro da tela |
| `SUPER ALT D` | pausa/retoma o clique por permanência (nariz) |
| `SUPER ALT O` | **painel de controle**: câmera ao vivo, calibração, ajustes e editor de gestos |
| `SUPER ALT K` | **lista de gestos**: menu de busca com todos os gestos e o que fazem (gerado do seu config) |

No SUPER + K, todos os atalhos aparecem como "HandMacro: …" (busque por "handmacro"). A lista do
`SUPER ALT K` também sai no terminal com `handmacro gestures --print`; para dar um nome próprio a
uma ação nela, use `descriptions = { c_shape_hold = "abrir Claude" }` em `[gestures]`.

A câmera só fica aberta enquanto algum modo está ligado. Dedo e nariz são exclusivos: ligar um
desliga o outro. Gestos combinam com qualquer um dos dois.

## Painel de controle

`SUPER ALT O` (ou `handmacro panel`) abre uma janela com:
- **câmera ao vivo** com os pontos da mão e do nariz, a pose reconhecida, um medidor do swipe
  (com a marca de onde ele dispara) e a lista dos últimos gestos disparados;
- **Gestos**: todos os gestos com a ação de cada um; trocar a ação (lista pronta ou comando
  próprio), desligar, restaurar o padrão, tempo de segurar e repetição, e adicionar gestos novos;
- **Ajustes / Dedo / Nariz**: todos os parâmetros com controles deslizantes, aplicados na hora;
- **calibração guiada**: swipe (mede seus swipes e sugere a distância), dedo (seu movimento
  confortável vira a largura da tela) e nariz (aponte para as 4 bordas da tela);
- **modo teste**: detecta e mostra os gestos sem executar as ações.

Tudo é salvo em `~/.config/handmacro/config.toml`, preservando seus comentários. Enquanto o painel
está aberto a câmera fica ligada. O painel só escuta em `127.0.0.1` e exige um token aleatório por
execução (ele consegue configurar comandos de shell, então outra página não pode acessá-lo).

## Preview ao vivo

Uma miniatura no canto inferior direito mostra os pontos da mão (e o nariz) que a câmera está vendo,
na posição em que aparecem no quadro, com o nome da pose e os modos ligados. Serve para saber se a
mão está enquadrada e se a pose está sendo reconhecida.

## Gestos

| Gesto | Ação padrão |
|---|---|
| **dois dedos juntos** (ou três) + movimento rápido para a esquerda / direita | próximo / anterior workspace |
| **tiro**: mão em "arma" (indicador + polegar esticados) e baixar o polegar | clique onde o cursor estiver |
| **coxinha** (todas as pontas dos dedos juntas) numa mão + swipe com a outra | leva a janela ativa para o workspace ao lado |
| **letra C** segurada ~0,8 s | abre o Claude Code num terminal |
| **duas mãos abertas** para a câmera ("pare") | pausa / retoma os gestos |

Ao disparar, aparece no topo um cartão com o desenho da mão animado pelo caminho do swipe, o nome
do gesto e a ação executada. Distâncias são medidas em "palmas", então funciona igual reclinado.
Swipes seguidos funcionam: dá para fazer swipe, voltar a mão e fazer de novo.

Pausado pelas duas mãos, a câmera continua ligada em baixa taxa (6 quadros/s) esperando as duas mãos
de novo. `SUPER ALT H` desliga de vez. Com `standby_on_start = true` a sessão já começa esperando
as duas mãos, sem precisar do teclado (a luz da câmera fica acesa).

Poses: `open_palm four three peace point gun rock fist thumbs_up thumbs_down pinch c_shape`.
Eventos: `<pose>_swipe_left|right|up|down`, `<pose>_hold`, `gun_fire`, `grab_swipe_left|right`.
Direções são do seu ponto de vista (a imagem é espelhada).

## Mouse pelo dedo

Como um touchpad no ar:
- **apontar** (indicador esticado, outros dedos fechados) = dedo encostado: o cursor segue a ponta do dedo
- **qualquer outra pose** = dedo levantado: o cursor fica parado; dá para reposicionar a mão
- **mexer o polegar** enquanto aponta (o mesmo "tiro" dos gestos) = clique, no ponto
  onde o cursor estava antes do polegar mexer
- **dois dedos** (indicador + médio) subindo/descendo = rolagem suave

O movimento é medido em "palmas", então funciona igual perto ou longe da câmera.

## Nariz

Mapeamento direto, sem aceleração: a mesma posição da cabeça sempre leva ao mesmo ponto da tela
(usa a pose 3D da cabeça, em graus). Mexer o corpo na cadeira não move o cursor. Ficar parado ~1 s
clica (um anel mostra o progresso); **abrir a boca** pausa/retoma o clique. Ao passar da borda da
tela, o ponto de referência acompanha, então é só voltar a cabeça.

## Configuração

Copie o que quiser mudar de [`src/handmacro/default.toml`](src/handmacro/default.toml) para
`~/.config/handmacro/config.toml` e rode `systemctl --user restart handmacro`.

```toml
[gestures.bindings]
fist_hold = "hypr: killactive"
thumbs_up_hold = "sh: omarchy-swayosd-client --output-volume raise"

[pointer]
gain_x = 35        # px por grau; menor = mais preciso, mais giro de cabeça

[finger]
gain = 600         # px por palma movida
thumb_click = false
```

## Testar / calibrar

```sh
systemctl --user stop handmacro
uv run handmacro run --preview --dry-run             # câmera com a pose detectada, não executa nada
uv run handmacro run --preview --finger --dry-run    # idem para o dedo (--pointer para o nariz)
systemctl --user start handmacro
journalctl --user -u handmacro -f -o cat | grep handmacro.   # logs ao vivo
```

## Instalação

Requisitos: Linux com **Hyprland** (Wayland), webcam, [uv](https://docs.astral.sh/uv/), e para o
overlay na tela `gtk4-layer-shell` + `python-gobject` no Python do sistema (Arch:
`sudo pacman -S gtk4-layer-shell python-gobject`). Alguns exemplos de ações usam comandos do
[Omarchy](https://omarchy.org), mas qualquer comando de shell ou dispatcher do Hyprland serve.

```sh
git clone https://github.com/GabrielLucre/handmacro ~/Projects/handmacro
cd ~/Projects/handmacro && uv sync

# serviço do usuário (inicia com a sessão, câmera desligada até usar um atalho)
ln -s ~/Projects/handmacro/systemd/handmacro.service ~/.config/systemd/user/
systemctl --user enable --now handmacro

# cliques/rolagem precisam de /dev/uinput (usuário no grupo input)
sudo cp udev/60-handmacro-uinput.rules /etc/udev/rules.d/
echo uinput | sudo tee /etc/modules-load.d/uinput.conf   # carrega o módulo em todo boot
sudo modprobe uinput
sudo udevadm control --reload && sudo udevadm trigger --sysname-match=uinput
```

Atalhos no Hyprland (ex.: `~/.config/hypr/bindings.conf`):

```ini
bindd = SUPER ALT, H, HandMacro: ligar/desligar gestos, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl toggle-gestures
bindd = SUPER ALT, M, HandMacro: ligar/desligar mouse pelo dedo, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl toggle-finger
bindd = SUPER ALT, N, HandMacro: ligar/desligar nariz, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl toggle-pointer
bindd = SUPER ALT, P, HandMacro: mostrar/esconder preview, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl live
bindd = SUPER ALT, C, HandMacro: centralizar cursor, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl center
bindd = SUPER ALT, D, HandMacro: pausar clique por permanência, exec, ~/Projects/handmacro/.venv/bin/handmacro ctl dwell
bindd = SUPER ALT, K, HandMacro: lista de gestos, exec, ~/Projects/handmacro/.venv/bin/handmacro gestures
bindd = SUPER ALT, O, HandMacro: painel de controle, exec, ~/Projects/handmacro/.venv/bin/handmacro panel
# painel abre flutuante e grande
windowrule = float on, match:class chrome-127\.0\.0\.1__-Default
windowrule = size 1300 840, match:class chrome-127\.0\.0\.1__-Default
windowrule = center on, match:class chrome-127\.0\.0\.1__-Default
```

Os modelos do MediaPipe são baixados em `~/.local/share/handmacro/models/` na primeira execução.

## Como funciona

- `daemon.py`: laço principal; câmera em thread própria (sempre o frame mais novo), MediaPipe em modo VIDEO, socket de controle em `$XDG_RUNTIME_DIR/handmacro.sock`.
- `hands.py`: pose pela curvatura de cada dedo (landmarks 3D, robusto à rotação), coxinha e letra C; swipe/hold por mão, medidos em palmas a partir do ponto mais distante da janela; bloqueia o swipe oposto logo depois.
- `pointer.py`: mapeamento linear sinal → cursor ancorado no início do movimento, com filtro One Euro; usado pelo nariz e pelo dedo.
- `finger.py`: mouse pelo dedo (apontar/levantar, clique pelo polegar, rolagem com dois dedos).
- `nose.py`: ângulos da cabeça, clique por permanência e expressões faciais (blendshapes).
- `hypr.py`: IPC direto no socket do Hyprland (`dispatch`, `movecursor`, `cursorpos`).
- `vmouse.py`: mouse virtual via uinput para clique e rolagem (inclusive alta resolução).
- `web.py` + `web/`: painel de controle (servidor HTTP local, telemetria por SSE, vídeo MJPEG); `userconfig.py` edita o config preservando comentários.
- `overlay.py`: camadas gtk4-layer-shell que não recebem cliques (anel do dwell, cartão do gesto, preview ao vivo); roda no Python do sistema (PyGObject).
