#!/usr/bin/env bash
# 下載本地語音需要的模型到 models/（都是 k2-fsa/sherpa-onnx 公開發布的檔案，合計約 1.5 GB）。
#   ./scripts/download_voice_models.sh
# Whisper（faster-whisper）第一次用到時會自己下載到 models/whisper，不用另外抓。
set -euo pipefail
cd "$(dirname "$0")/.." && mkdir -p models/speaker && cd models
BASE=https://github.com/k2-fsa/sherpa-onnx/releases/download
get() {  # get <release 路徑> <解開後的資料夾>
  [ -d "$2" ] && { echo "已經有 $2"; return; }
  echo "下載 $2 …"; curl -fL --retry 3 "$BASE/$1" | tar xj
}
get asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2 sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17   # 中英文辨識
get asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2 sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8                 # 英文辨識
get tts-models/kokoro-multi-lang-v1_0.tar.bz2 kokoro-multi-lang-v1_0                                                       # 語音合成
[ -f speaker/3dspeaker_campplus_zh_en.onnx ] || curl -fL --retry 3 -o speaker/3dspeaker_campplus_zh_en.onnx \
  "$BASE/speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"                           # 聲紋
echo "完成。"
