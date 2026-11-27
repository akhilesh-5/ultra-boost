/*
 * Clean-room 64-bit VST 2.x ABI definitions for Ultra Boost DSP.
 * Field order, packing, magic number, flags, and opcodes match the
 * documented clean-room VST 2.x binary ABI (8-byte struct packing).
 */

#pragma once

#include <cstdint>

#pragma pack(push, 8)

struct AEffect;

typedef intptr_t (*audioMasterCallback)(
    AEffect* effect,
    int32_t opcode,
    int32_t index,
    intptr_t value,
    void* ptr,
    float opt
);

typedef intptr_t (*AEffectDispatcherProc)(
    AEffect* effect,
    int32_t opcode,
    int32_t index,
    intptr_t value,
    void* ptr,
    float opt
);

typedef void (*AEffectProcessProc)(
    AEffect* effect,
    float** inputs,
    float** outputs,
    int32_t sampleFrames
);

typedef void (*AEffectProcessDoubleProc)(
    AEffect* effect,
    double** inputs,
    double** outputs,
    int32_t sampleFrames
);

typedef void (*AEffectSetParameterProc)(
    AEffect* effect,
    int32_t index,
    float parameter
);

typedef float (*AEffectGetParameterProc)(
    AEffect* effect,
    int32_t index
);

constexpr int32_t kEffectMagic = 0x56737450;  // 'VstP'

enum VstAEffectFlags : int32_t {
    effFlagsHasEditor = 1 << 0,
    effFlagsCanReplacing = 1 << 4,
    effFlagsProgramChunks = 1 << 5,
    effFlagsIsSynth = 1 << 8,
    effFlagsNoSoundInStop = 1 << 9,
    effFlagsCanDoubleReplacing = 1 << 12,
};

enum VstAEffectOpcodes : int32_t {
    effOpen = 0,
    effClose = 1,
    effSetProgram = 2,
    effGetProgram = 3,
    effSetProgramName = 4,
    effGetProgramName = 5,
    effGetParamLabel = 6,
    effGetParamDisplay = 7,
    effGetParamName = 8,
    effSetSampleRate = 10,
    effSetBlockSize = 11,
    effMainsChanged = 12,
    effCanDo = 51,
    effGetEffectName = 45,
    effGetVendorString = 47,
    effGetProductString = 48,
    effGetVendorVersion = 49,
    effGetTailSize = 52,
    effGetVstVersion = 58,
    effStartProcess = 71,
    effStopProcess = 72,
};

enum VstHostOpcodes : int32_t {
    audioMasterVersion = 1,
};

struct AEffect {
    int32_t magic;
    AEffectDispatcherProc dispatcher;
    AEffectProcessProc process;
    AEffectSetParameterProc setParameter;
    AEffectGetParameterProc getParameter;

    int32_t numPrograms;
    int32_t numParams;
    int32_t numInputs;
    int32_t numOutputs;
    int32_t flags;

    void* resvd1;
    void* resvd2;

    int32_t initialDelay;
    int32_t realQualities;
    int32_t offQualities;
    float ioRatio;

    void* object;
    void* user;

    int32_t uniqueID;
    int32_t version;

    AEffectProcessProc processReplacing;
    AEffectProcessDoubleProc processDoubleReplacing;

    char future[56];
};

#pragma pack(pop)
