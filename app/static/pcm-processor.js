/**
 * AudioWorkletProcessor that downsamples native mic audio (44.1kHz / 48kHz)
 * to 16kHz Int16 mono PCM in ~100ms chunks (1600 samples = 3200 bytes)
 * and emits RMS energy for the live voice waveform.
 */
class Pcm16kProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.chunkSamples = 1600; // 100ms at 16kHz
    this.outBuffer = new Int16Array(this.chunkSamples);
    this.outIndex = 0;
    this.phase = 0;
    this.energySum = 0;
    this.energyCount = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input.length) return true;
    const ch = input[0];
    if (!ch || !ch.length) return true;

    const ratio = sampleRate / this.targetRate;
    let pos = this.phase;

    while (pos < ch.length) {
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const s0 = ch[idx] || 0;
      const s1 = ch[Math.min(idx + 1, ch.length - 1)] || s0;
      const sample = s0 + (s1 - s0) * frac;

      this.energySum += sample * sample;
      this.energyCount += 1;

      const clamped = Math.max(-1, Math.min(1, sample));
      this.outBuffer[this.outIndex++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;

      if (this.outIndex >= this.chunkSamples) {
        const rms = Math.sqrt(this.energySum / Math.max(1, this.energyCount));
        const copy = this.outBuffer.slice(0);
        this.port.postMessage({ pcm: copy.buffer, rms }, [copy.buffer]);
        this.outIndex = 0;
        this.energySum = 0;
        this.energyCount = 0;
      }

      pos += ratio;
    }

    this.phase = pos - ch.length;
    return true;
  }
}

registerProcessor("pcm-16k-processor", Pcm16kProcessor);
