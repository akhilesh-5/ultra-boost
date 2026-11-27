/*
 * Ultra Boost Speaker-Safe DSP Engine (64-bit VST 2.4 Plugin).
 *
 * Designed for Equalizer APO system-wide audio enhancement without
 * speaker damage, digital clipping, or ear-fatiguing harshness:
 *   1. 10 Hz DC blocker (prevents asymmetric speaker coil heating)
 *   2. 65 Hz 2nd-order Butterworth HPF (sub-sonic excursion protection)
 *   3. Adaptive dynamic boost up to +18.06 dB (VLC-style cubic curve)
 *   4. Psychoacoustic anti-harshness EQ (tames 3.4 kHz glare & brittle highs)
 *   5. Soft-knee harmonic saturator + O(1) true-peak lookahead brickwall limiter
 *   6. Long-term RMS thermal speaker guard + finite safety clamp
 */

#include "vst2_abi.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdio>
#include <cstring>

namespace {

constexpr int kNumParams = 6;
constexpr int kMaxLookahead = 256;
constexpr float kPi = 3.14159265358979323846f;
constexpr float kHardClipLimit = 0.96f;

enum ParamIndex : int32_t {
    kParamBoost = 0,     // 0.0 -> 100% (0 dB), 1.0 -> 200% (+18.06 dB)
    kParamSmart = 1,     // Adaptive upward program AGC [0..1]
    kParamSafeEQ = 2,    // Anti-harshness presence/air shaping [0..1]
    kParamBassGuard = 3, // Sub-sonic 65 Hz excursion protection [0..1]
    kParamCeiling = 4,   // Brickwall ceiling: -3.0 dBFS to -0.5 dBFS [0..1]
    kParamBypass = 5,    // >= 0.5 bypasses boost & shaping cleanly
};

inline float clampf(float x, float lo, float hi) {
    return (x < lo) ? lo : ((x > hi) ? hi : x);
}

inline float sanitizef(float x) {
    return std::isfinite(x) ? x : 0.0f;
}

struct Biquad {
    float b0 = 1.0f;
    float b1 = 0.0f;
    float b2 = 0.0f;
    float a1 = 0.0f;
    float a2 = 0.0f;
    float z1 = 0.0f;
    float z2 = 0.0f;

    void reset() {
        z1 = 0.0f;
        z2 = 0.0f;
    }

    void setBypass() {
        b0 = 1.0f;
        b1 = 0.0f;
        b2 = 0.0f;
        a1 = 0.0f;
        a2 = 0.0f;
    }

    void setHighPass(float fs, float fc, float q) {
        fc = clampf(fc, 10.0f, fs * 0.45f);
        float w0 = 2.0f * kPi * fc / fs;
        float cosW = std::cos(w0);
        float sinW = std::sin(w0);
        float alpha = sinW / (2.0f * q);
        float a0 = 1.0f + alpha;
        float invA0 = 1.0f / a0;
        b0 = ((1.0f + cosW) * 0.5f) * invA0;
        b1 = -(1.0f + cosW) * invA0;
        b2 = ((1.0f + cosW) * 0.5f) * invA0;
        a1 = (-2.0f * cosW) * invA0;
        a2 = (1.0f - alpha) * invA0;
    }

    void setPeaking(float fs, float fc, float q, float gainDb) {
        if (std::fabs(gainDb) < 0.01f || fc >= fs * 0.45f) {
            setBypass();
            return;
        }
        float A = std::pow(10.0f, gainDb / 40.0f);
        float w0 = 2.0f * kPi * fc / fs;
        float cosW = std::cos(w0);
        float sinW = std::sin(w0);
        float alpha = sinW / (2.0f * q);
        float a0 = 1.0f + alpha / A;
        float invA0 = 1.0f / a0;
        b0 = (1.0f + alpha * A) * invA0;
        b1 = (-2.0f * cosW) * invA0;
        b2 = (1.0f - alpha * A) * invA0;
        a1 = (-2.0f * cosW) * invA0;
        a2 = (1.0f - alpha / A) * invA0;
    }

    void setHighShelf(float fs, float fc, float slopeQ, float gainDb) {
        if (std::fabs(gainDb) < 0.01f || fc >= fs * 0.45f) {
            setBypass();
            return;
        }
        float A = std::pow(10.0f, gainDb / 40.0f);
        float w0 = 2.0f * kPi * fc / fs;
        float cosW = std::cos(w0);
        float sinW = std::sin(w0);
        float alpha = sinW / (2.0f * slopeQ);
        float twoSqrtAAlpha = 2.0f * std::sqrt(A) * alpha;
        float a0 = (A + 1.0f) - (A - 1.0f) * cosW + twoSqrtAAlpha;
        float invA0 = 1.0f / a0;
        b0 = (A * ((A + 1.0f) + (A - 1.0f) * cosW + twoSqrtAAlpha)) * invA0;
        b1 = (-2.0f * A * ((A - 1.0f) + (A + 1.0f) * cosW)) * invA0;
        b2 = (A * ((A + 1.0f) + (A - 1.0f) * cosW - twoSqrtAAlpha)) * invA0;
        a1 = (2.0f * ((A - 1.0f) - (A + 1.0f) * cosW)) * invA0;
        a2 = ((A + 1.0f) - (A - 1.0f) * cosW - twoSqrtAAlpha) * invA0;
    }

    inline float process(float x) {
        float y = b0 * x + z1;
        z1 = b1 * x - a1 * y + z2;
        z2 = b2 * x - a2 * y;
        // Guard against denormals and numerical blowup
        if (std::fabs(z1) < 1e-24f) z1 = 0.0f;
        if (std::fabs(z2) < 1e-24f) z2 = 0.0f;
        return y;
    }
};

struct MinDequeEntry {
    int64_t index;
    float gain;
};

static_assert(offsetof(AEffect, magic) == 0, "VST2 ABI offset mismatch: magic");
static_assert(offsetof(AEffect, dispatcher) == 8, "VST2 ABI offset mismatch: dispatcher");
static_assert(offsetof(AEffect, setParameter) == 24, "VST2 ABI offset mismatch: setParameter");
static_assert(offsetof(AEffect, getParameter) == 32, "VST2 ABI offset mismatch: getParameter");
static_assert(offsetof(AEffect, numParams) == 44, "VST2 ABI offset mismatch: numParams");
static_assert(offsetof(AEffect, flags) == 56, "VST2 ABI offset mismatch: flags");
static_assert(offsetof(AEffect, object) == 96, "VST2 ABI offset mismatch: object");
static_assert(offsetof(AEffect, processReplacing) == 120, "VST2 ABI offset mismatch: processReplacing");
static_assert(offsetof(AEffect, processDoubleReplacing) == 128, "VST2 ABI offset mismatch: processDoubleReplacing");
static_assert(sizeof(AEffect) == 192, "VST2 ABI size mismatch: AEffect");

class UltraBoostDSP {
public:
    AEffect effect{};
    audioMasterCallback masterCallback = nullptr;

    float params[kNumParams]{0.0f, 1.0f, 1.0f, 1.0f, 0.80f, 0.0f};
    float sampleRate = 48000.0f;
    int32_t blockSize = 1024;
    bool active = true;

    // Filter state per channel (stereo)
    float dcPrevX[2]{0.0f, 0.0f};
    float dcPrevY[2]{0.0f, 0.0f};
    float dcR = 0.9986f;

    Biquad hpf[2];
    Biquad harshDip[2];
    Biquad airShelf[2];

    // Dynamics & AGC state
    float rmsEnvSq = 0.0f;
    float smoothGain = 1.0f;
    float thermalEnvSq = 0.0f;
    float thermalGain = 1.0f;

    // Lookahead limiter state
    int lookaheadLen = 144;
    int halfWindowLen = 72;
    float delayL[kMaxLookahead]{};
    float delayR[kMaxLookahead]{};
    float reqGainDelay[kMaxLookahead]{};
    int delayPos = 0;

    // Monotonic min-deque for O(1) sliding window minimum over lookahead
    MinDequeEntry minDeque[kMaxLookahead]{};
    int64_t dqHead = 0;
    int64_t dqTail = 0;
    int64_t sampleCounter = 0;

    // Release hold + boxcar smoother
    float heldGain = 1.0f;
    float smoothRing[kMaxLookahead]{};
    double smoothSum = 0.0;
    int smoothPos = 0;
    int smoothResyncCounter = 0;

    UltraBoostDSP(audioMasterCallback master) : masterCallback(master) {
        std::memset(&effect, 0, sizeof(effect));
        effect.magic = kEffectMagic;
        effect.dispatcher = &dispatcherEntry;
        effect.process = &processReplacingEntry;
        effect.setParameter = &setParameterEntry;
        effect.getParameter = &getParameterEntry;
        effect.numPrograms = 1;
        effect.numParams = kNumParams;
        effect.numInputs = 2;
        effect.numOutputs = 2;
        effect.flags = effFlagsCanReplacing | effFlagsNoSoundInStop | effFlagsCanDoubleReplacing;
        effect.initialDelay = 0;
        effect.ioRatio = 1.0f;
        effect.object = this;
        effect.uniqueID = 0x55425354;  // 'UBST'
        effect.version = 1000;
        effect.processReplacing = &processReplacingEntry;
        effect.processDoubleReplacing = &processDoubleReplacingEntry;

        updateSampleRate(48000.0f);
    }

    void updateSampleRate(float fs) {
        if (fs < 8000.0f || fs > 384000.0f) {
            fs = 48000.0f;
        }
        sampleRate = fs;
        dcR = clampf(1.0f - (2.0f * kPi * 10.0f / fs), 0.990f, 0.9999f);

        // ~3.0 ms lookahead capped cleanly inside static ring buffer
        lookaheadLen = std::min(kMaxLookahead, std::max(32, static_cast<int>(std::lround(0.003f * fs))));
        halfWindowLen = std::max(16, lookaheadLen / 2);

        recomputeFilters();
        resetState();
    }

    void recomputeFilters() {
        float boost = clampf(params[kParamBoost], 0.0f, 1.0f);
        float safeEq = clampf(params[kParamSafeEQ], 0.0f, 1.0f);

        for (int ch = 0; ch < 2; ++ch) {
            hpf[ch].setHighPass(sampleRate, 65.0f, 0.70710678f);
            float dipDb = -1.8f * boost * safeEq;
            float shelfDb = -0.8f * boost * safeEq;
            harshDip[ch].setPeaking(sampleRate, 3300.0f, 1.0f, dipDb);
            airShelf[ch].setHighShelf(sampleRate, 10000.0f, 0.70710678f, shelfDb);
        }
    }

    inline float computeTargetGain() const {
        float boostNorm = clampf(params[kParamBoost], 0.0f, 1.0f);
        float volMult = 1.0f + boostNorm;
        return volMult * volMult * volMult;  // 1.0x .. 8.0x (+18.06 dB)
    }

    void resetState() {
        for (int ch = 0; ch < 2; ++ch) {
            dcPrevX[ch] = 0.0f;
            dcPrevY[ch] = 0.0f;
            hpf[ch].reset();
            harshDip[ch].reset();
            airShelf[ch].reset();
        }
        rmsEnvSq = 0.0f;
        // Initialize smoothGain at targetGain so Equalizer APO config reloads never dip/wobble
        smoothGain = computeTargetGain();
        thermalEnvSq = 0.0f;
        thermalGain = 1.0f;

        std::fill_n(delayL, kMaxLookahead, 0.0f);
        std::fill_n(delayR, kMaxLookahead, 0.0f);
        std::fill_n(reqGainDelay, kMaxLookahead, 1.0f);
        std::fill_n(smoothRing, kMaxLookahead, 1.0f);
        delayPos = 0;
        smoothPos = 0;
        smoothSum = static_cast<double>(halfWindowLen);
        dqHead = 0;
        dqTail = 0;
        sampleCounter = 0;
        heldGain = 1.0f;
    }

    inline float getCeilingLinear() const {
        float c = clampf(params[kParamCeiling], 0.0f, 1.0f);
        // -3.0 dBFS at 0.0 to -0.5 dBFS at 1.0
        float db = -3.0f + 2.5f * c;
        return clampf(std::pow(10.0f, db / 20.0f), 0.70f, 0.945f);
    }

    inline void pushMinDeque(int64_t idx, float gain) {
        while (dqTail > dqHead) {
            int64_t last = (dqTail - 1) & (kMaxLookahead - 1);
            if (minDeque[last].gain >= gain) {
                --dqTail;
            } else {
                break;
            }
        }
        minDeque[dqTail & (kMaxLookahead - 1)] = {idx, gain};
        ++dqTail;
        int64_t minValid = idx - static_cast<int64_t>(halfWindowLen) + 1;
        while (dqHead < dqTail && minDeque[dqHead & (kMaxLookahead - 1)].index < minValid) {
            ++dqHead;
        }
    }

    inline void processSamplePair(float inL, float inR, float& outL, float& outR) {
        inL = sanitizef(inL);
        inR = sanitizef(inR);

        if (params[kParamBypass] >= 0.5f) {
            outL = clampf(inL, -kHardClipLimit, kHardClipLimit);
            outR = clampf(inR, -kHardClipLimit, kHardClipLimit);
            return;
        }

        // 1. 10 Hz DC Blocker (protects voice coil from DC bias)
        float l = inL - dcPrevX[0] + dcR * dcPrevY[0];
        dcPrevX[0] = inL;
        dcPrevY[0] = (std::fabs(l) < 1e-24f) ? 0.0f : l;

        float r = inR - dcPrevX[1] + dcR * dcPrevY[1];
        dcPrevX[1] = inR;
        dcPrevY[1] = (std::fabs(r) < 1e-24f) ? 0.0f : r;

        // 2. 65 Hz Sub-Sonic Speaker Excursion Guard
        if (params[kParamBassGuard] >= 0.5f) {
            l = hpf[0].process(l);
            r = hpf[1].process(r);
        }

        // 3. Adaptive Smart Boost (VLC-style cubic curve up to +18.06 dB)
        float boostNorm = clampf(params[kParamBoost], 0.0f, 1.0f);
        float targetGain = computeTargetGain();

        float smart = clampf(params[kParamSmart], 0.0f, 1.0f);
        float instEnergy = 0.5f * (l * l + r * r);
        float atkAlpha = 1.0f - std::exp(-1.0f / (0.055f * sampleRate));
        float relAlpha = 1.0f - std::exp(-1.0f / (0.420f * sampleRate));
        float envAlpha = (instEnergy > rmsEnvSq) ? atkAlpha : relAlpha;
        rmsEnvSq += envAlpha * (instEnergy - rmsEnvSq);

        float rms = std::sqrt(std::max(rmsEnvSq, 1e-12f));
        float desiredGain = targetGain;
        if (smart > 0.001f && targetGain > 1.001f) {
            // Give quiet dialogue full +18 dB while lifting normal media noticeably toward -5.4 dBFS target
            float safeRmsCeiling = 0.36f + 0.18f * boostNorm;  // up to 0.54 (~ -5.35 dBFS) at 200%
            float minFloor = 1.0f + 1.8f * boostNorm;          // at least 2.8x (+8.9 dB) drive at 200%
            float rmsCap = std::max(minFloor, safeRmsCeiling / std::max(rms, 1e-5f));
            float smartGain = std::min(targetGain, rmsCap);
            desiredGain = targetGain + smart * (smartGain - targetGain);
        }

        float glideAlpha = 1.0f - std::exp(-1.0f / (0.035f * sampleRate));
        smoothGain += glideAlpha * (desiredGain - smoothGain);

        l *= smoothGain;
        r *= smoothGain;

        // 4. Anti-Harshness Psychoacoustic Taming (3.4 kHz presence dip + warm top-end)
        if (boostNorm > 0.001f && params[kParamSafeEQ] > 0.001f) {
            l = airShelf[0].process(harshDip[0].process(l));
            r = airShelf[1].process(harshDip[1].process(r));
        }

        float ceiling = getCeilingLinear();

        // 5. Soft Analog-Style Pre-Limiter Saturation Knee (eliminates sharp odd-harmonic harshness)
        float kneeStart = ceiling * 0.72f;
        float kneeSpan = ceiling * 1.35f - kneeStart;
        auto softKnee = [kneeStart, kneeSpan](float x) -> float {
            float ax = std::fabs(x);
            if (ax <= kneeStart) return x;
            float shaped = kneeStart + kneeSpan * std::tanh((ax - kneeStart) / kneeSpan);
            return (x >= 0.0f) ? shaped : -shaped;
        };
        l = softKnee(l);
        r = softKnee(r);

        // 6. True-Peak O(1) Lookahead Brickwall Limiter (guaranteed <= ceiling)
        float peakIn = std::max(std::fabs(l), std::fabs(r));
        float reqGain = (peakIn > ceiling) ? (ceiling / peakIn) : 1.0f;

        // Read exiting delayed sample (delayed by lookaheadLen)
        float delL = delayL[delayPos];
        float delR = delayR[delayPos];
        float delReqGain = reqGainDelay[delayPos];

        delayL[delayPos] = l;
        delayR[delayPos] = r;
        reqGainDelay[delayPos] = reqGain;
        delayPos = (delayPos + 1) % lookaheadLen;

        // Track min required gain inside lookahead window
        pushMinDeque(sampleCounter++, reqGain);
        float winMinGain = minDeque[dqHead & (kMaxLookahead - 1)].gain;

        // Fast downward track, smooth 120 ms release hold
        if (winMinGain < heldGain) {
            heldGain = winMinGain;
        } else {
            float limRelAlpha = 1.0f - std::exp(-1.0f / (0.120f * sampleRate));
            heldGain += limRelAlpha * (winMinGain - heldGain);
        }

        // Boxcar average over halfWindowLen finishes ramping cleanly BEFORE exiting sample arrives
        smoothSum -= static_cast<double>(smoothRing[smoothPos]);
        smoothRing[smoothPos] = heldGain;
        smoothSum += static_cast<double>(heldGain);
        smoothPos = (smoothPos + 1) % halfWindowLen;
        if (++smoothResyncCounter >= 4096) {
            smoothResyncCounter = 0;
            double acc = 0.0;
            for (int k = 0; k < halfWindowLen; ++k) acc += static_cast<double>(smoothRing[k]);
            smoothSum = acc;
        }
        float limEnv = clampf(static_cast<float>(smoothSum / static_cast<double>(halfWindowLen)), 0.0f, 1.0f);

        // Exact mathematical backstop so float drift can never cause even 1 ULP overshoot
        float finalLimGain = std::min(limEnv, delReqGain);
        float limL = clampf(sanitizef(delL * finalLimGain), -ceiling, ceiling);
        float limR = clampf(sanitizef(delR * finalLimGain), -ceiling, ceiling);

        // 7. Long-Term Thermal Speaker Guard (post-limiter feedforward ease for > -5 dBFS sustained blast)
        float postEnergy = 0.5f * (limL * limL + limR * limR);
        float thermAlpha = (postEnergy > thermalEnvSq)
                               ? (1.0f - std::exp(-1.0f / (1.20f * sampleRate)))
                               : (1.0f - std::exp(-1.0f / (2.50f * sampleRate)));
        thermalEnvSq += thermAlpha * (postEnergy - thermalEnvSq);
        float thermRms = std::sqrt(std::max(thermalEnvSq, 1e-12f));
        float targetThermGain = 1.0f;
        if (thermRms > 0.562f) {  // > -5.0 dBFS continuous RMS
            targetThermGain = clampf(0.562f / thermRms, 0.72f, 1.0f);  // up to -2.8 dB protective ease
        }
        float thermGlide = 1.0f - std::exp(-1.0f / (0.40f * sampleRate));
        thermalGain += thermGlide * (targetThermGain - thermalGain);

        outL = clampf(limL * thermalGain, -ceiling, ceiling);
        outR = clampf(limR * thermalGain, -ceiling, ceiling);
    }

    static intptr_t dispatcherEntry(
        AEffect* effect,
        int32_t opcode,
        int32_t index,
        intptr_t value,
        void* ptr,
        float opt
    ) {
        auto* self = static_cast<UltraBoostDSP*>(effect ? effect->object : nullptr);
        if (!self) return 0;

        switch (opcode) {
            case effOpen:
                return 0;
            case effClose:
                delete self;
                return 0;
            case effSetProgram:
            case effGetProgram:
                return 0;
            case effGetProgramName:
                if (ptr) std::snprintf(static_cast<char*>(ptr), 24, "SpeakerSafe Boost");
                return 0;
            case effGetParamName:
                if (ptr) {
                    const char* names[kNumParams] = {
                        "Boost", "Smart", "SafeEQ", "BassGrd", "Ceiling", "Bypass"
                    };
                    const char* name = (index >= 0 && index < kNumParams) ? names[index] : "";
                    std::snprintf(static_cast<char*>(ptr), 8, "%s", name);
                }
                return 0;
            case effGetParamLabel:
                if (ptr) {
                    const char* labels[kNumParams] = {"%", "%", "on", "Hz", "dB", "on"};
                    const char* lbl = (index >= 0 && index < kNumParams) ? labels[index] : "";
                    std::snprintf(static_cast<char*>(ptr), 8, "%s", lbl);
                }
                return 0;
            case effGetParamDisplay:
                if (ptr && index >= 0 && index < kNumParams) {
                    float v = self->params[index];
                    if (index == kParamBoost) {
                        std::snprintf(static_cast<char*>(ptr), 8, "%d", static_cast<int>(std::lround(100.0f + 100.0f * v)));
                    } else if (index == kParamCeiling) {
                        float db = -3.0f + 2.5f * v;
                        std::snprintf(static_cast<char*>(ptr), 8, "%.1f", db);
                    } else {
                        std::snprintf(static_cast<char*>(ptr), 8, "%.2f", v);
                    }
                }
                return 0;
            case effSetSampleRate:
                self->updateSampleRate(opt);
                return 0;
            case effSetBlockSize:
                self->blockSize = static_cast<int32_t>(value);
                return 0;
            case effMainsChanged:
                if (value == 0) {
                    self->active = false;
                } else {
                    self->resetState();
                    self->active = true;
                }
                return 0;
            case effStartProcess:
                self->active = true;
                return 0;
            case effStopProcess:
                self->active = false;
                return 0;
            case effGetEffectName:
                if (ptr) std::snprintf(static_cast<char*>(ptr), 32, "Ultra Boost DSP");
                return 1;
            case effGetVendorString:
                if (ptr) std::snprintf(static_cast<char*>(ptr), 64, "Ultra Boost Audio");
                return 1;
            case effGetProductString:
                if (ptr) std::snprintf(static_cast<char*>(ptr), 64, "Ultra Boost SpeakerSafe VST2");
                return 1;
            case effGetVendorVersion:
                return 1000;
            case effCanDo:
                if (ptr) {
                    const char* s = static_cast<const char*>(ptr);
                    if (std::strcmp(s, "bypass") == 0) return 1;
                }
                return 0;
            case effGetTailSize:
                return self->lookaheadLen;
            case effGetVstVersion:
                return 2400;
            default:
                return 0;
        }
    }

    static void setParameterEntry(AEffect* effect, int32_t index, float parameter) {
        auto* self = static_cast<UltraBoostDSP*>(effect ? effect->object : nullptr);
        if (!self || index < 0 || index >= kNumParams) return;
        self->params[index] = clampf(sanitizef(parameter), 0.0f, 1.0f);
        if (index == kParamBoost || index == kParamSafeEQ) {
            self->recomputeFilters();
            if (index == kParamBoost) {
                self->smoothGain = self->computeTargetGain();
            }
        }
    }

    static float getParameterEntry(AEffect* effect, int32_t index) {
        auto* self = static_cast<UltraBoostDSP*>(effect ? effect->object : nullptr);
        if (!self || index < 0 || index >= kNumParams) return 0.0f;
        return self->params[index];
    }

    static void processReplacingEntry(
        AEffect* effect,
        float** inputs,
        float** outputs,
        int32_t sampleFrames
    ) {
        auto* self = static_cast<UltraBoostDSP*>(effect ? effect->object : nullptr);
        if (!self || !inputs || !outputs || sampleFrames <= 0) return;
        const float* inL = inputs[0];
        const float* inR = inputs[1] ? inputs[1] : inputs[0];
        float* outL = outputs[0];
        float* outR = outputs[1] ? outputs[1] : outputs[0];
        if (!inL || !outL) return;

        for (int32_t i = 0; i < sampleFrames; ++i) {
            float l = 0.0f;
            float r = 0.0f;
            self->processSamplePair(inL[i], inR[i], l, r);
            outL[i] = l;
            if (outputs[1]) outR[i] = r;
        }
    }

    static void processDoubleReplacingEntry(
        AEffect* effect,
        double** inputs,
        double** outputs,
        int32_t sampleFrames
    ) {
        auto* self = static_cast<UltraBoostDSP*>(effect ? effect->object : nullptr);
        if (!self || !inputs || !outputs || sampleFrames <= 0) return;
        const double* inL = inputs[0];
        const double* inR = inputs[1] ? inputs[1] : inputs[0];
        double* outL = outputs[0];
        double* outR = outputs[1] ? outputs[1] : outputs[0];
        if (!inL || !outL) return;

        for (int32_t i = 0; i < sampleFrames; ++i) {
            float l = 0.0f;
            float r = 0.0f;
            self->processSamplePair(static_cast<float>(inL[i]), static_cast<float>(inR[i]), l, r);
            outL[i] = static_cast<double>(l);
            if (outputs[1]) outR[i] = static_cast<double>(r);
        }
    }
};

}  // namespace

extern "C" __declspec(dllexport) AEffect* VSTPluginMain(audioMasterCallback audioMaster) {
    if (audioMaster) {
        if (!audioMaster(nullptr, audioMasterVersion, 0, 0, nullptr, 0.0f)) {
            return nullptr;
        }
    }
    auto* dsp = new UltraBoostDSP(audioMaster);
    return &dsp->effect;
}
