# Guia de GPU — NVIDIA e Intel

O Vision Face usa **ONNX Runtime**. O backend é escolhido pelo Hardware Manager
(`app/face/hardware.py`) na ordem configurada; *Configurações → Diagnóstico da aceleração* mostra o que foi detectado, o
provedor em uso e o motivo de cada escolha ou recusa.

| Backend | Provedor (ordem) | Pacote Python | Placas |
|---|---|---|---|
| nvidia | TensorRT → CUDA → DirectML | `onnxruntime-gpu` (CUDA/TensorRT) ou `onnxruntime-directml` | GeForce, RTX/Quadro, Tesla/Ada |
| intel | OpenVINO → DirectML | `onnxruntime-openvino` ou `onnxruntime-directml` | Iris Xe, Arc, UHD, NPU (OpenVINO) |
| cpu | CPUExecutionProvider | `onnxruntime` | Qualquer x86-64 |

## Padrão do instalador Windows

O instalador traz `onnxruntime-directml`: funciona com placas **NVIDIA e Intel** no Windows 10/11 sem
instalar CUDA ou OpenVINO, só com o driver de vídeo atualizado. É a opção recomendada para a maioria.

## NVIDIA com CUDA/TensorRT (máximo desempenho)

1. Driver NVIDIA recente (`nvidia-smi` deve responder).
2. CUDA 12 e cuDNN 9 compatíveis com a versão do ONNX Runtime; TensorRT opcional.
3. No ambiente Python do servidor: `pip uninstall onnxruntime-directml` e `pip install onnxruntime-gpu`.
4. Reconhecimento Facial → Configurações → **Recarregar o serviço**. O provedor deve aparecer como `TensorrtExecutionProvider` ou
   `CUDAExecutionProvider`. Várias placas: escolha em *Placas usadas*.

## Intel com OpenVINO

1. Driver gráfico Intel atualizado (Arc/Iris Xe) ou driver da NPU.
2. `pip uninstall onnxruntime-directml` e `pip install onnxruntime-openvino`.
3. Reconhecimento Facial → Configurações → **Recarregar o serviço**. O provedor deve aparecer como `OpenVINOExecutionProvider` com o dispositivo
   (GPU, CPU ou NPU).

## Fallback e falhas

- Se o backend pedido não existir, o serviço usa o próximo (quando *Usar o processador se a placa
  falhar* estiver ligado) e mostra **fallback** no painel com o motivo.
- Durante o uso, 3 erros seguidos de inferência marcam o backend como falho e recarregam no próximo.
- Com o fallback desligado, o serviço para com o erro visível (nada é escondido).

## Decodificação de vídeo

A decodificação das câmeras é feita pelo FFmpeg do Vision IA. A aceleração (NVDEC/QSV/D3D11VA) é
testada no computador antes de ser ligada; se falhar num fluxo, aquele fluxo volta para o processador sozinho. Com 32 câmeras, **a decodificação
pesa tanto quanto a IA** no processador (veja o benchmark): use o fluxo extra (sub-stream) para análise
e aceleração por hardware.

## Dimensionamento (referência)

| Cenário | Recomendação |
|---|---|
| Até 8 câmeras, 1–2 análises/s | Processador de 4 núcleos (sem GPU) |
| 16–32 câmeras, 1–2 análises/s | 8+ núcleos com decodificação por hardware, ou GPU integrada Intel / NVIDIA de entrada |
| 32 câmeras, 4 análises/s, modo direto | NVIDIA dedicada (ex.: RTX 3060/4060 ou superior) ou Intel Arc |

Medição real neste projeto (só processador, 4 núcleos): [benchmark/README.md](benchmark/README.md).
**Os números com GPU precisam ser medidos no hardware do cliente** com `scripts/face_benchmark.py`:

```bash
python scripts/face_benchmark.py --rtsp "rtsp://usuario:senha@ip:554/canal{n}" --cameras 32 --fps 2 --backend nvidia
```
