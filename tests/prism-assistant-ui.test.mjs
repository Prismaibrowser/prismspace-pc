import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';

import { DEFAULT_VOICE_SETTINGS } from '../lib/desktop-settings.ts';
import {
  encodeFloat32ChunksToWav,
  mapMicrophoneError,
  mapPhaseToOrbProps,
} from '../lib/prism-voice-helpers.ts';

test('DEFAULT_VOICE_SETTINGS uses safe opt-in defaults with zero recording persistence', () => {
  assert.equal(DEFAULT_VOICE_SETTINGS.enabled, false);
  assert.equal(DEFAULT_VOICE_SETTINGS.wake_word_enabled, false);
  assert.equal(DEFAULT_VOICE_SETTINGS.wake_phrase, 'Prism');
  assert.equal(DEFAULT_VOICE_SETTINGS.save_recordings, false);
  assert.equal(DEFAULT_VOICE_SETTINGS.answer_simple_in_floating, true);
  assert.equal(DEFAULT_VOICE_SETTINGS.open_complex_in_swarm, true);
});

test('mapPhaseToOrbProps maps all Prism lifecycle phases to SignalOrb API accurately', () => {
  const idle = mapPhaseToOrbProps('idle', '#00df81', 0.8);
  assert.equal(idle.orbState, 'idle');
  assert.equal(idle.level, undefined);

  const listening = mapPhaseToOrbProps('listening', '#00df81', 0.42);
  assert.equal(listening.orbState, 'listening');
  assert.equal(listening.level, 0.42);

  const thinking = mapPhaseToOrbProps('processing', '#00df81', 0.9);
  assert.equal(thinking.orbState, 'thinking');
  assert.equal(thinking.level, undefined);

  const working = mapPhaseToOrbProps('agent_working', '#00df81', undefined);
  assert.equal(working.orbState, 'thinking');

  const speaking = mapPhaseToOrbProps('speaking', '#00df81', 0.75);
  assert.equal(speaking.orbState, 'speaking');
  assert.equal(speaking.level, 0.75);

  const err = mapPhaseToOrbProps('permission_denied', '#00df81', 0.5);
  assert.equal(err.orbState, 'idle');
  assert.equal(err.color, '#f43f5e');
  assert.equal(err.level, undefined);
});

test('SignalOrb source supports paused, level, state, and prefers-reduced-motion', () => {
  const src = fs.readFileSync(
    path.resolve('components/SignalOrb.jsx'),
    'utf8',
  );
  assert.match(src, /paused\s*=\s*false/);
  assert.match(src, /prefers-reduced-motion/);
  assert.match(src, /opts\.level/);
  assert.match(src, /rates\s*=\s*\{\s*idle:/);
});

test('encodeFloat32ChunksToWav produces valid 16kHz mono PCM WAV in memory', async () => {
  const chunk = new Float32Array(1600).fill(0.1);
  const blob = encodeFloat32ChunksToWav([chunk], 16000, 16000);
  const bytes = new Uint8Array(await blob.arrayBuffer());
  assert.equal(bytes.length, 44 + 1600 * 2);
  assert.equal(String.fromCharCode(...bytes.slice(0, 4)), 'RIFF');
  assert.equal(String.fromCharCode(...bytes.slice(8, 12)), 'WAVE');
});

test('mapMicrophoneError handles permission denied and missing devices clearly', () => {
  const originalNavigator = globalThis.navigator;
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: { mediaDevices: { getUserMedia: async () => null } },
  });
  try {
    const denied = mapMicrophoneError(Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }));
    assert.equal(denied.code, 'permission_denied');

    const missing = mapMicrophoneError(Object.assign(new Error('Not found'), { name: 'NotFoundError' }));
    assert.equal(missing.code, 'no_microphone');

    const busy = mapMicrophoneError(Object.assign(new Error('In use'), { name: 'NotReadableError' }));
    assert.equal(busy.code, 'device_busy');
  } finally {
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: originalNavigator,
    });
  }
});
