import React from 'react';

export function SegmentedControl({ options = [], value, onChange, disabled = false, ariaLabel = 'Options' }) {
  return (
    <div className="segmented-control" role="radiogroup" aria-label={ariaLabel}>
      {options.map((opt) => (
        <button
          key={opt}
          type="button"
          role="radio"
          aria-checked={value === opt}
          className={`segment-btn ${value === opt ? 'segment-active' : ''}`}
          onClick={() => onChange(opt)}
          disabled={disabled}
        >
          {opt.charAt(0).toUpperCase() + opt.slice(1)}
        </button>
      ))}
    </div>
  );
}
