import React from 'react';
import { Minus, Plus } from 'lucide-react';

export function Stepper({ value = 1, min = 1, max = 20, onChange, disabled = false }) {
  return (
    <div className="stepper-control">
      <button
        type="button"
        className="btn-stepper"
        onClick={() => onChange(Math.max(min, value - 1))}
        disabled={disabled || value <= min}
        aria-label="Decrease travelers"
      >
        <Minus size={14} />
      </button>
      <span className="stepper-count">{value}</span>
      <button
        type="button"
        className="btn-stepper"
        onClick={() => onChange(Math.min(max, value + 1))}
        disabled={disabled || value >= max}
        aria-label="Increase travelers"
      >
        <Plus size={14} />
      </button>
    </div>
  );
}
