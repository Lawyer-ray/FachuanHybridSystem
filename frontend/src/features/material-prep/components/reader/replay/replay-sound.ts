import type { ReplayBgmStyle } from './replay-script'

interface PluckOptions {
  freq: number
  endFreq?: number
  dur?: number
  vol?: number
  pan?: number
  delay?: number
  attack?: number
  toBgm?: boolean
}

interface ChimeOptions {
  freq: number
  dur?: number
  vol?: number
  pan?: number
  delay?: number
  toBgm?: boolean
}

interface NoiseOptions {
  dur?: number
  startF?: number
  endF?: number
  vol?: number
  q?: number
  pan?: number
  delay?: number
  toBgm?: boolean
}

const CYBER_CHORDS = [
  { bass: 110.0, arp: [220.0, 261.63, 329.63, 392.0, 493.88, 659.25, 493.88, 392.0] },
  { bass: 174.61, arp: [174.61, 220.0, 261.63, 329.63, 392.0, 523.25, 392.0, 329.63] },
  { bass: 130.81, arp: [261.63, 329.63, 392.0, 493.88, 587.33, 783.99, 587.33, 493.88] },
  { bass: 196.0, arp: [196.0, 246.94, 293.66, 329.63, 392.0, 493.88, 392.0, 293.66] },
] as const

const WORKSHOP_BARS = [
  { bass: 130.81, notes: [523.25, 0, 659.25, 783.99, 0, 659.25, 880.0, 783.99] },
  { bass: 146.83, notes: [587.33, 0, 698.46, 880.0, 0, 698.46, 987.77, 880.0] },
  { bass: 164.81, notes: [659.25, 0, 783.99, 987.77, 0, 783.99, 1046.5, 987.77] },
  { bass: 196.0, notes: [783.99, 659.25, 0, 587.33, 523.25, 0, 587.33, 659.25] },
] as const

function createCleanRoomImpulse(c: AudioContext, seconds = 0.85, decay = 3.4): AudioBuffer {
  const len = Math.floor(c.sampleRate * seconds)
  const buf = c.createBuffer(2, len, c.sampleRate)
  for (let ch = 0; ch < 2; ch++) {
    const d = buf.getChannelData(ch)
    for (let i = 0; i < len; i++) {
      d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, decay)
    }
  }
  return buf
}

/**
 * 清透音乐化拟音 + 可选多轨律动 BGM 音序器（0 低频嗡鸣、0 锯齿波）。
 * 默认 bgmStyle = 'off'（用户可在展开的播放器中自由开启「星际律动 / 灵动工坊」）。
 */
export class ReplaySoundEngine {
  private ac: AudioContext | null = null
  private preBus: GainNode | null = null
  private bgmBus: GainNode | null = null
  private userGain: GainNode | null = null
  private sfxOn = true
  private bgmStyle: ReplayBgmStyle = 'off'
  private volScale = 1.35
  private bgmTimer: number | null = null
  private bgmStep = 0
  private bgmNextNoteTime = 0
  private bgmIntensity = 1

  setEnabled(on: boolean): void {
    this.sfxOn = on
    if (!on) this.stopBgm()
  }

  setVolume(mult: number): void {
    this.volScale = mult
    if (this.userGain && this.ac) {
      this.userGain.gain.setTargetAtTime(mult, this.ac.currentTime, 0.03)
    }
  }

  setBgmStyle(style: ReplayBgmStyle, shouldPlay: boolean): void {
    this.bgmStyle = style
    if (style === 'off' || !shouldPlay || !this.sfxOn) {
      this.stopBgm()
    } else {
      this.startBgm()
    }
  }

  setBgmIntensity(level: number): void {
    this.bgmIntensity = level
  }

  private ensure(): AudioContext | null {
    if (!this.sfxOn || typeof window === 'undefined') return null
    try {
      if (!this.ac) {
        const AudioCtor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext
        if (!AudioCtor) return null
        const c = new AudioCtor()
        const hp = c.createBiquadFilter()
        hp.type = 'highpass'
        hp.frequency.value = 85

        const limiter = c.createDynamicsCompressor()
        limiter.threshold.value = -4
        limiter.knee.value = 8
        limiter.ratio.value = 12
        limiter.attack.value = 0.003
        limiter.release.value = 0.1
        hp.connect(limiter)
        limiter.connect(c.destination)

        const uGain = c.createGain()
        uGain.gain.value = this.volScale
        uGain.connect(hp)

        const pBus = c.createGain()
        pBus.gain.value = 1.0
        pBus.connect(uGain)

        const bBus = c.createGain()
        bBus.gain.value = 0.78
        bBus.connect(uGain)

        const conv = c.createConvolver()
        conv.buffer = createCleanRoomImpulse(c)
        const bp = c.createBiquadFilter()
        bp.type = 'bandpass'
        bp.frequency.value = 1750
        bp.Q.value = 0.7
        const wet = c.createGain()
        wet.gain.value = 0.22
        pBus.connect(conv)
        bBus.connect(conv)
        conv.connect(bp)
        bp.connect(wet)
        wet.connect(uGain)

        this.ac = c
        this.userGain = uGain
        this.preBus = pBus
        this.bgmBus = bBus
      }
      if (this.ac.state === 'suspended') void this.ac.resume()
      return this.ac
    } catch {
      return null
    }
  }

  private connectPanned(c: AudioContext, src: AudioNode, pan: number, dest: AudioNode, t0: number): void {
    if (typeof c.createStereoPanner === 'function') {
      const p = c.createStereoPanner()
      p.pan.setValueAtTime(Math.max(-1, Math.min(1, pan)), t0)
      src.connect(p)
      p.connect(dest)
    } else {
      src.connect(dest)
    }
  }

  private schedulePluck(t0: number, opts: PluckOptions): void {
    const c = this.ensure()
    const dest = opts.toBgm ? this.bgmBus : this.preBus
    if (!c || !dest) return
    const dur = opts.dur ?? 0.22
    const vol = opts.vol ?? 0.26
    const pan = opts.pan ?? 0
    const attack = opts.attack ?? 0.005

    const osc1 = c.createOscillator()
    const osc2 = c.createOscillator()
    const g2 = c.createGain()
    const g = c.createGain()

    osc1.type = 'sine'
    osc1.frequency.setValueAtTime(opts.freq, t0)
    if (opts.endFreq) osc1.frequency.exponentialRampToValueAtTime(Math.max(55, opts.endFreq), t0 + dur)

    osc2.type = 'triangle'
    osc2.frequency.setValueAtTime(opts.freq * 2, t0)
    if (opts.endFreq) osc2.frequency.exponentialRampToValueAtTime(Math.max(110, opts.endFreq * 2), t0 + dur)
    g2.gain.setValueAtTime(0.2, t0)
    g2.gain.exponentialRampToValueAtTime(0.001, t0 + Math.min(0.065, dur * 0.45))

    g.gain.setValueAtTime(0.0001, t0)
    g.gain.linearRampToValueAtTime(vol, t0 + attack)
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur)

    osc1.connect(g)
    osc2.connect(g2)
    g2.connect(g)
    this.connectPanned(c, g, pan, dest, t0)
    osc1.start(t0)
    osc2.start(t0)
    osc1.stop(t0 + dur + 0.03)
    osc2.stop(t0 + dur + 0.03)
  }

  private scheduleChime(t0: number, opts: ChimeOptions): void {
    const c = this.ensure()
    const dest = opts.toBgm ? this.bgmBus : this.preBus
    if (!c || !dest) return
    const dur = opts.dur ?? 0.3
    const vol = opts.vol ?? 0.22
    const pan = opts.pan ?? 0

    const car = c.createOscillator()
    const over = c.createOscillator()
    const overG = c.createGain()
    const g = c.createGain()

    car.type = 'sine'
    car.frequency.setValueAtTime(opts.freq, t0)
    over.type = 'sine'
    over.frequency.setValueAtTime(opts.freq * 3, t0)
    overG.gain.setValueAtTime(vol * 0.22, t0)
    overG.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.05)

    g.gain.setValueAtTime(0.0001, t0)
    g.gain.linearRampToValueAtTime(vol, t0 + 0.004)
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur)

    car.connect(g)
    over.connect(overG)
    overG.connect(g)
    this.connectPanned(c, g, pan, dest, t0)
    car.start(t0)
    over.start(t0)
    car.stop(t0 + dur + 0.03)
    over.stop(t0 + 0.07)
  }

  private scheduleNoise(t0: number, opts: NoiseOptions): void {
    const c = this.ensure()
    const dest = opts.toBgm ? this.bgmBus : this.preBus
    if (!c || !dest) return
    const dur = opts.dur ?? 0.12
    const len = Math.max(128, Math.floor(c.sampleRate * dur))
    const buf = c.createBuffer(1, len, c.sampleRate)
    const d = buf.getChannelData(0)
    for (let i = 0; i < len; i++) d[i] = Math.random() * 2 - 1

    const src = c.createBufferSource()
    src.buffer = buf
    const flt = c.createBiquadFilter()
    flt.type = 'bandpass'
    flt.Q.value = opts.q ?? 3.5
    flt.frequency.setValueAtTime(opts.startF ?? 3200, t0)
    if (opts.endF) flt.frequency.exponentialRampToValueAtTime(Math.max(180, opts.endF), t0 + dur)

    const g = c.createGain()
    g.gain.setValueAtTime(0.0001, t0)
    g.gain.linearRampToValueAtTime(opts.vol ?? 0.14, t0 + Math.min(0.015, dur * 0.25))
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur)

    src.connect(flt)
    flt.connect(g)
    this.connectPanned(c, g, opts.pan ?? 0, dest, t0)
    src.start(t0)
    src.stop(t0 + dur + 0.02)
  }

  private warmPluck(opts: PluckOptions): void {
    const c = this.ensure()
    if (!c) return
    this.schedulePluck(c.currentTime + (opts.delay ?? 0), opts)
  }

  private crystalChime(opts: ChimeOptions): void {
    const c = this.ensure()
    if (!c) return
    this.scheduleChime(c.currentTime + (opts.delay ?? 0), opts)
  }

  private silkAir(opts: NoiseOptions): void {
    const c = this.ensure()
    if (!c) return
    this.scheduleNoise(c.currentTime + (opts.delay ?? 0), opts)
  }

  private microSnap(pitch = 1400, vol = 0.2, pan = 0, delay = 0): void {
    this.silkAir({ dur: 0.022, startF: pitch * 2.2, endF: pitch, vol: vol * 0.72, q: 4.5, pan, delay })
    this.warmPluck({ freq: pitch, endFreq: pitch * 0.48, dur: 0.042, vol, pan, delay, attack: 0.002 })
  }

  private scheduleBgmStep(step: number, t: number): void {
    if (!this.sfxOn || this.bgmStyle === 'off') return
    if (this.bgmStyle === 'cyber') {
      const chord = CYBER_CHORDS[Math.floor(step / 8) % CYBER_CHORDS.length]!
      const pos = step % 8
      const noteF = chord.arp[pos]!
      const pan = (pos % 2 === 0 ? -1 : 1) * 0.28
      this.schedulePluck(t, { freq: noteF, dur: 0.19, vol: pos === 0 ? 0.16 : 0.12, pan, attack: 0.004, toBgm: true })
      if (pos === 0) this.schedulePluck(t, { freq: chord.bass, dur: 0.28, vol: 0.2, attack: 0.006, toBgm: true })
      if (pos === 4 && this.bgmIntensity >= 2) {
        this.schedulePluck(t, { freq: chord.bass * 1.5, dur: 0.2, vol: 0.14, attack: 0.006, toBgm: true })
      }
      if (this.bgmIntensity >= 2 && (pos === 0 || pos === 4)) {
        this.schedulePluck(t, { freq: 150, endFreq: 58, dur: 0.095, vol: 0.24, attack: 0.002, toBgm: true })
      }
      if (this.bgmIntensity >= 2 && (pos === 2 || pos === 6)) {
        this.scheduleNoise(t, { dur: 0.032, startF: 6500, endF: 4200, vol: 0.09, q: 3.0, pan: 0.15, toBgm: true })
      }
      if (this.bgmIntensity >= 3 && (pos === 3 || pos === 6)) {
        this.scheduleChime(t, { freq: noteF * 2, dur: 0.22, vol: 0.095, pan: -pan * 1.4, toBgm: true })
      }
      return
    }

    const bar = WORKSHOP_BARS[Math.floor(step / 8) % WORKSHOP_BARS.length]!
    const pos = step % 8
    const f = bar.notes[pos]!
    if (pos === 0 || pos === 4) {
      this.schedulePluck(t, { freq: pos === 0 ? bar.bass : bar.bass * 1.5, dur: 0.18, vol: 0.2, attack: 0.004, toBgm: true })
    }
    if (f > 0) {
      this.schedulePluck(t, { freq: f, dur: 0.15, vol: 0.15, pan: ((pos % 3) - 1) * 0.3, attack: 0.003, toBgm: true })
    }
    if (this.bgmIntensity >= 2 && pos % 2 === 1) {
      this.scheduleNoise(t, { dur: 0.024, startF: 5400, endF: 3600, vol: 0.075, q: 4.0, toBgm: true })
    }
  }

  startBgm(): void {
    const c = this.ensure()
    if (!c || this.bgmStyle === 'off') return
    this.stopBgm()
    this.bgmStep = 0
    this.bgmNextNoteTime = c.currentTime + 0.08
    this.bgmTimer = window.setInterval(() => {
      if (!this.ac || !this.sfxOn || this.bgmStyle === 'off') return
      const stepDur = this.bgmStyle === 'workshop' ? 0.145 : 0.165
      while (this.bgmNextNoteTime < this.ac.currentTime + 0.12) {
        this.scheduleBgmStep(this.bgmStep, this.bgmNextNoteTime)
        this.bgmNextNoteTime += stepDur
        this.bgmStep += 1
      }
    }, 35)
  }

  stopBgm(): void {
    if (this.bgmTimer !== null) {
      window.clearInterval(this.bgmTimer)
      this.bgmTimer = null
    }
  }

  rewindSweep(): void {
    this.silkAir({ dur: 0.82, startF: 2600, endF: 780, vol: 0.2, q: 2.2, pan: -0.2 })
    ;[1318.51, 1174.66, 987.77, 880.0, 783.99, 659.25, 587.33, 523.25].forEach((f, i) => {
      this.crystalChime({ freq: f, dur: 0.34, vol: 0.22, pan: 0.6 - i * 0.17, delay: i * 0.09 })
    })
    this.microSnap(980, 0.26, 0, 0.88)
  }

  dockBootPing(idx: number, totalSlots: number): void {
    const scale = [523.25, 587.33, 659.25, 783.99, 880.0, 987.77, 1046.5]
    const f = scale[idx % scale.length]!
    const pan = totalSlots > 1 ? -0.6 + (idx / (totalSlots - 1)) * 1.2 : 0
    this.microSnap(1200 + idx * 95, 0.19, pan)
    this.warmPluck({ freq: f, dur: 0.32, vol: 0.3, pan, delay: 0.015 })
    if (idx === totalSlots - 1) {
      ;[523.25, 659.25, 783.99, 987.77].forEach((cf, ci) => {
        this.crystalChime({ freq: cf, dur: 0.48, vol: 0.16, pan: -0.25 + ci * 0.16, delay: 0.14 + ci * 0.035 })
      })
    }
  }

  pageScanGlide(pNo: number): void {
    const colPan = ((pNo - 1) % 3) * 0.45 - 0.45
    const roots = [392.0, 440.0, 493.88, 523.25, 587.33]
    const r = roots[(pNo - 1) % roots.length]!
    this.warmPluck({ freq: r, dur: 0.19, vol: 0.22, pan: colPan })
    this.crystalChime({ freq: r * 1.5, dur: 0.22, vol: 0.18, pan: colPan, delay: 0.05 })
  }

  boxLockTick(idx: number, pNo: number): void {
    const colPan = ((pNo - 1) % 3) * 0.42 - 0.42
    const melody = [523.25, 587.33, 659.25, 783.99, 880.0, 1046.5, 1174.66, 1318.51]
    const f = melody[idx % melody.length]!
    this.microSnap(1500, 0.15, colPan)
    this.warmPluck({ freq: f, dur: 0.14, vol: 0.22, pan: colPan })
    this.crystalChime({ freq: f * 1.5, dur: 0.13, vol: 0.12, pan: 0.68, delay: 0.16 })
  }

  divergenceLock(stationIdx: number): void {
    const roots = [587.33, 659.25, 698.46, 783.99, 880.0]
    const root = roots[stationIdx % roots.length]!
    this.microSnap(1350, 0.22)
    this.crystalChime({ freq: root, dur: 0.24, vol: 0.28, pan: -0.15 })
    this.crystalChime({ freq: root * 1.498, dur: 0.34, vol: 0.3, pan: 0.15, delay: 0.08 })
    this.crystalChime({ freq: 1567.98, dur: 0.2, vol: 0.22, pan: -0.72, delay: 0.25 })
    this.warmPluck({ freq: 349.23, endFreq: 220, dur: 0.12, vol: 0.26, pan: 0.72, delay: 0.28 })
  }

  plasmaPreCharge(): void {
    ;[880.0, 1046.5, 1318.51].forEach((f, i) => {
      this.microSnap(f * 1.2, 0.15, 0, i * 0.095)
      this.crystalChime({ freq: f, dur: 0.1, vol: 0.15, delay: i * 0.095 })
    })
  }

  plasmaSlice(cutIdx: number): void {
    this.silkAir({ dur: 0.14, startF: 3600, endF: 1100, vol: 0.32, q: 2.0 })
    this.microSnap(1850, 0.32)
    this.warmPluck({ freq: 240, endFreq: 98, dur: 0.13, vol: 0.38, attack: 0.003 })
    const chordRoot = 587.33 + cutIdx * 45
    this.warmPluck({ freq: chordRoot, dur: 0.22, vol: 0.24, pan: -0.7, delay: 0.24 })
    this.crystalChime({ freq: chordRoot * 1.25, dur: 0.26, vol: 0.2, pan: -0.65, delay: 0.29 })
  }

  weldConfirm(): void {
    this.microSnap(1100, 0.24)
    this.warmPluck({ freq: 523.25, dur: 0.24, vol: 0.26, pan: -0.15, delay: 0.04 })
    this.crystalChime({ freq: 783.99, dur: 0.34, vol: 0.28, pan: 0.15, delay: 0.13 })
  }

  provenanceHandshake(): void {
    for (let k = 0; k < 4; k++) this.microSnap(1600 + k * 120, 0.17, 0.55, 0.05 + k * 0.055)
    ;[523.25, 659.25, 783.99, 987.77, 1174.66, 1567.98].forEach((f, i) => {
      this.crystalChime({ freq: f, dur: 0.34, vol: 0.24, pan: -0.1 + i * 0.15, delay: 0.1 + i * 0.055 })
    })
  }

  finaleChord(): void {
    ;[261.63, 392.0, 493.88, 587.33, 659.25, 783.99, 1046.5].forEach((f, i) => {
      this.warmPluck({ freq: f, dur: 1.15, vol: i < 2 ? 0.28 : 0.22, pan: -0.45 + i * 0.15, delay: i * 0.045, attack: 0.012 })
    })
  }

  dispose(): void {
    this.stopBgm()
    if (this.ac && this.ac.state !== 'closed') {
      void this.ac.close().catch(() => {})
    }
    this.ac = null
  }
}
