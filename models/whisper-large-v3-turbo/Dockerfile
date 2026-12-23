FROM debian:13-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates cmake curl g++ git make
ARG SOURCE
# Compressed to half its size, which is quicker too.
RUN curl -fsSL -o /model.bin "https://huggingface.co/${SOURCE%@*}/resolve/${SOURCE#*@}/ggml-large-v3-turbo-q8_0.bin" \
  && echo "317eb69c11673c9de1e1f0d459b253999804ec71ac4c23c17ecf5fbe24e259a1  /model.bin" | sha256sum -c
# Built here, not downloaded, so that it uses everything this computer's processor can do. v1.9.6.
RUN git init -q /src && cd /src \
  && git fetch -q --depth 1 https://github.com/ggml-org/whisper.cpp 96ec4d9823e9d0211944172da35f9f29134af990 \
  && git checkout -q FETCH_HEAD \
  && cmake -B out -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DWHISPER_BUILD_TESTS=OFF \
  && cmake --build out -j "$(nproc)" --target whisper-server
# Finds the parts where someone speaks. Without it, Whisper makes up words for silence and noise.
RUN curl -fsSL -o /vad.bin https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/ggml-silero-v6.2.0.bin \
  && echo "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987  /vad.bin" | sha256sum -c

FROM debian:13-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update && apt-get install -y --no-install-recommends curl ffmpeg libgomp1 \
  && rm -rf /var/lib/apt/lists/* && useradd whisper
COPY --from=build /src/out/bin/whisper-server /usr/local/bin/
COPY --from=build /model.bin /vad.bin /
# It doesn't have the list of models that `ai` asks a server for, but it can serve files.
ARG NAME
RUN mkdir -p /public/v1 && echo "{\"data\": [{\"id\": \"$NAME\"}]}" >/public/v1/models
USER whisper
# It writes the recording here while it works.
WORKDIR /tmp
HEALTHCHECK --start-period=5m CMD ["curl", "-sf", "http://localhost:8000/health"]
ENTRYPOINT ["whisper-server", "--host", "0.0.0.0", "--port", "8000", "--model", "/model.bin", "--public", "/public"]
CMD ["--inference-path", "/v1/audio/transcriptions", "--convert", "--language", "auto", "--threads", "8", \
     "--vad", "--vad-model", "/vad.bin"]
