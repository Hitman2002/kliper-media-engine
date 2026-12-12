# INFRA-0 — GPU akceleracija

## Provereno na hostu

RTX 4000 SFF Ada Generation, 20475 MiB VRAM; NVIDIA driver 595.91.07. Snapshot: oko 4182 MiB zauzeto od postojećeg `tritonserver`, oko 15839 MiB slobodno, 56 °C, 25–26 W, encoder/decoder 0%. Driver prijavljuje podršku do CUDA 13.2; **instalirani Toolkit (`nvcc`) je 11.5.119**. Host FFmpeg 7.1.5 iz prilagođenog build-a prikazuje `h264_nvenc`, `hevc_nvenc`, `av1_nvenc` i CUVID dekodere. NVIDIA Container Toolkit 1.20.1 i CDI uređaj postoje; Docker ne prikazuje zaseban `nvidia` runtime. Nije pokrenut GPU smoke test niti FFmpeg encode/decode.

[NVIDIA za ovaj model](https://www.nvidia.com/en-us/products/workstations/rtx-4000-sff/) navodi dva NVENC i dva NVDEC engine-a, sa AV1 podrškom. [NVIDIA FFmpeg vodič](https://docs.nvidia.com/video-technologies/video-codec-sdk/13.0/ffmpeg-with-nvidia-gpu/index.html) potvrđuje nazive H.264/HEVC/AV1 NVENC enkodera. To ne dokazuje kompatibilnost svakog kontejnerskog build-a, kodeka, pix_fmt-a ili profila.

## Predlog GPU worker-a

Originalni ingest i DVR prvo rade kao stream copy na CPU-u. GPU worker uključiti samo za pojedinačne output transcode profile; svaki posao ima sopstveni retry i ograničenje. Početno najviše **jedan** 1080p50 posao u staging-u, uz merenje uticaja na Triton; povećavati samo po benchmark rezultatima. Ne obećavati fiksni broj sesija na osnovu broja NVENC engine-a. GPU nije rezervisan ekskluzivno, a 70 W limit i postojeće opterećenje utiču na kapacitet. Pad GPU worker-a ne sme zaustaviti originalni DVR.

U budućem Compose-u koristiti eksplicitnu GPU device reservation sa `capabilities: [gpu]` prema [Docker dokumentaciji](https://docs.docker.com/compose/how-tos/gpu-support/), ili potvrđen CDI način prema [NVIDIA dokumentaciji](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html). `count` i `device_ids` se ne kombinuju. Kontejnerski GPU pristup mora biti potvrđen kratkim smoke testom tek u odobrenoj implementacionoj fazi. Ne montirati host Docker socket ili sve `/dev` uređaje.

## Plan provera, nije izvršeno

1. Potvrditi GPU vidljivost u odobrenom staging kontejneru i tačnu verziju njegovog FFmpeg build-a.
2. Kratki sintetički H.264 NVENC i NVDEC smoke test; zatim HEVC i AV1 samo ako izlazni protokoli/klijenti to zahtevaju.
3. Meriti real-time speed, encoder/decoder utilization, VRAM, temperaturu, power, CPU i kvalitet/gubitke pri jednom, pa dva kontrolisana output-a.
4. Testirati pad GPU worker-a i eksplicitnu politiku CPU fallback-a; originalni DVR mora nastaviti.
