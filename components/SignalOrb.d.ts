import type { CSSProperties } from 'react';

export type SignalOrbState = 'idle' | 'listening' | 'thinking' | 'speaking';

export interface SignalOrbProps {
  state?: SignalOrbState;
  level?: number;
  size?: number;
  color?: string;
  highlight?: string;
  speed?: number;
  intensity?: number;
  sensitivity?: number;
  followPointer?: boolean;
  paused?: boolean;
  onClick?: () => void;
  ariaLabel?: string;
  className?: string;
  style?: CSSProperties;
}

export default function SignalOrb(props: SignalOrbProps): JSX.Element;

