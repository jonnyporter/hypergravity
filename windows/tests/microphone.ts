import assert from "node:assert/strict";
import type { ListenOptions, Listening, SpeechTrouble } from "../src/api/speech";
import { Ear } from "../src/state/ear";

/** A microphone and a clock that the test moves. */
export class TestMicrophone {
  time = 0;
  starts = 0;
  finishes = 0;
  isOpen = false;
  trouble: SpeechTrouble | null = null;
  options!: ListenOptions;

  listen = (options: ListenOptions): Listening => {
    assert.ok(!this.isOpen);
    this.options = options;
    this.starts += 1;
    if (this.trouble) options.onError?.(this.trouble);
    else {
      this.isOpen = true;
      options.onReady?.();
    }
    return {
      finishSegment: () => void (this.finishes += 1),
      stop: () => void (this.isOpen = false),
    };
  };

  ear(): Ear {
    return new Ear(this.listen, () => this.time);
  }

  hear(words: string, isFinal = false): void {
    this.options.onSegment?.(words, isFinal);
  }

  pause(seconds: number, rms = 0.001): void {
    this.time += seconds;
    this.options.onLevel?.(rms);
  }
}
