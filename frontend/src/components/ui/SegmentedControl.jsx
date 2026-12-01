import React from 'react';

export function SegmentedControl({ options = [], value, onChange, disabled = false, ariaLabel = 'Options' }) {
  return (
    <div className="segmented-control" role="radiogroup" aria-label={ariaLabel}>
      {options.map((opt) => {
        const optVal = typeof opt === 'string' ? opt : opt.value;
        const optLabel = typeof opt === 'string'
          ? opt.charAt(0).toUpperCase() + opt.slice(1)
          : opt.label;
        return (
          <button
            key={optVal}
            type="button"
            role="radio"
            aria-checked={value === optVal}
            className={`segment-btn ${value === optVal ? 'segment-active' : ''}`}
            onClick={() => onChange(optVal)}
            disabled={disabled}
          >
            {optLabel}
          </button>
        );
      })}
    </div>
  );
}
