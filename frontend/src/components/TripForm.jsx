import React, { useState } from 'react';
import { Sparkles, Calendar, DollarSign, Users, Compass, Loader2 } from 'lucide-react';
import { Button } from './ui/Button';
import { Stepper } from './ui/Stepper';
import { SegmentedControl } from './ui/SegmentedControl';

const COMMON_CURRENCIES = ['USD', 'EUR', 'GBP', 'INR', 'JPY', 'CAD', 'AUD', 'CHF', 'SGD', 'THB', 'HKD', 'NZD'];
const INTEREST_OPTIONS = [
  'Art & Museums', 'Food & Dining', 'Historical Sites', 'Nature & Outdoors',
  'Shopping', 'Architecture', 'Nightlife', 'Relaxation',
];

function getLocalDateISO() {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function TripForm({ onSubmit, disabled }) {
  const [formData, setFormData] = useState({
    origin: '', destination: '', start_date: '', end_date: '',
    budget: '', currency: 'USD', travelers: 1, interests: [], style: 'mid',
    trip_type: 'round_trip',
  });
  const [errors, setErrors] = useState({});

  const validate = () => {
    const errs = {};
    const today = getLocalDateISO();
    if (!formData.origin.trim()) errs.origin = 'Origin city is required';
    if (!formData.destination.trim()) errs.destination = 'Destination is required';
    if (!formData.start_date) errs.start_date = 'Start date required';
    else if (formData.start_date < today) errs.start_date = 'Cannot be in past';

    if (!formData.end_date) errs.end_date = 'End date required';
    else if (formData.start_date && formData.end_date < formData.start_date) errs.end_date = 'Must be ≥ start date';
    else if (formData.start_date && formData.end_date) {
      const days = Math.round((new Date(formData.end_date) - new Date(formData.start_date)) / 86400000) + 1;
      if (days > 14) errs.end_date = `Max 14 days (${days} selected)`;
    }

    const budgetNum = parseFloat(formData.budget);
    if (!formData.budget || isNaN(budgetNum) || budgetNum <= 0) errs.budget = 'Must be > 0';

    const curr = (formData.currency || '').trim().toUpperCase();
    if (!curr || curr.length !== 3 || !/^[A-Z]{3}$/.test(curr)) errs.currency = '3-letter code';

    setErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const handleChange = (e) => {
    const { name, value } = e.target;
    setFormData((prev) => ({ ...prev, [name]: value }));
    if (errors[name]) setErrors((prev) => ({ ...prev, [name]: null }));
  };

  const toggleInterest = (interest) => {
    setFormData((prev) => ({
      ...prev,
      interests: prev.interests.includes(interest)
        ? prev.interests.filter((i) => i !== interest)
        : [...prev.interests, interest],
    }));
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!validate()) return;
    onSubmit({
      ...formData,
      origin: formData.origin.trim(), destination: formData.destination.trim(),
      budget: parseFloat(formData.budget), currency: formData.currency.trim().toUpperCase(),
      travelers: parseInt(formData.travelers, 10),
    });
  };

  return (
    <form className="trip-form" onSubmit={handleSubmit} noValidate>
      <div className="form-group-section">
        <div className="section-label"><Compass size={14} className="icon-cerulean" /> Route</div>
        <div className="form-row">
          <div className="field-block">
            <label htmlFor="origin">Origin *</label>
            <input
              id="origin" name="origin" type="text" placeholder="e.g. New York"
              value={formData.origin} onChange={handleChange} disabled={disabled}
              className={errors.origin ? 'input-error' : ''}
            />
            {errors.origin && <span className="field-error-msg">{errors.origin}</span>}
          </div>
          <div className="field-block">
            <label htmlFor="destination">Destination *</label>
            <input
              id="destination" name="destination" type="text" placeholder="e.g. Paris"
              value={formData.destination} onChange={handleChange} disabled={disabled}
              className={errors.destination ? 'input-error' : ''}
            />
            {errors.destination && <span className="field-error-msg">{errors.destination}</span>}
          </div>
        </div>
        <div className="form-row" style={{ marginTop: '10px' }}>
          <div className="field-block">
            <label>Flight Trip Type</label>
            <SegmentedControl
              options={[
                { value: 'round_trip', label: 'Round-trip' },
                { value: 'one_way', label: 'One-way' },
              ]}
              value={formData.trip_type}
              onChange={(val) => setFormData((p) => ({ ...p, trip_type: val }))}
              disabled={disabled}
              ariaLabel="Flight Trip Type"
            />
          </div>
        </div>
      </div>

      <div className="form-group-section">
        <div className="section-label"><Calendar size={14} className="icon-cerulean" /> Dates (max 14 days)</div>
        <div className="form-row">
          <div className="field-block">
            <label htmlFor="start_date">Start Date *</label>
            <input
              id="start_date" name="start_date" type="date" value={formData.start_date}
              onChange={handleChange} disabled={disabled} className={errors.start_date ? 'input-error' : ''}
            />
            {errors.start_date && <span className="field-error-msg">{errors.start_date}</span>}
          </div>
          <div className="field-block">
            <label htmlFor="end_date">End Date *</label>
            <input
              id="end_date" name="end_date" type="date" value={formData.end_date}
              onChange={handleChange} disabled={disabled} className={errors.end_date ? 'input-error' : ''}
            />
            {errors.end_date && <span className="field-error-msg">{errors.end_date}</span>}
          </div>
        </div>
      </div>

      <div className="form-group-section">
        <div className="section-label"><DollarSign size={14} className="icon-cerulean" /> Financials</div>
        <div className="form-row">
          <div className="field-block flex-2">
            <label htmlFor="budget">Budget *</label>
            <input
              id="budget" name="budget" type="number" step="0.01" min="1" placeholder="e.g. 2500"
              value={formData.budget} onChange={handleChange} disabled={disabled}
              className={errors.budget ? 'input-error' : ''}
            />
            {errors.budget && <span className="field-error-msg">{errors.budget}</span>}
          </div>
          <div className="field-block flex-1">
            <label htmlFor="currency">Currency *</label>
            <select id="currency" name="currency" value={formData.currency} onChange={handleChange} disabled={disabled}>
              {COMMON_CURRENCIES.map((c) => (<option key={c} value={c}>{c}</option>))}
            </select>
          </div>
        </div>
      </div>

      <div className="form-group-section">
        <div className="section-label"><Users size={14} className="icon-cerulean" /> Travelers & Style</div>
        <div className="form-row align-center">
          <div className="field-block">
            <label>Travelers</label>
            <Stepper
              value={formData.travelers}
              onChange={(val) => setFormData((p) => ({ ...p, travelers: val }))}
              disabled={disabled}
            />
          </div>
          <div className="field-block">
            <label>Travel Style</label>
            <SegmentedControl
              options={['budget', 'mid', 'luxury']}
              value={formData.style}
              onChange={(val) => setFormData((p) => ({ ...p, style: val }))}
              disabled={disabled}
              ariaLabel="Travel Style"
            />
          </div>
        </div>
      </div>

      <div className="form-group-section">
        <label className="section-label">Interests & Vibe</label>
        <div className="chips-grid">
          {INTEREST_OPTIONS.map((interest) => {
            const isSelected = formData.interests.includes(interest);
            return (
              <button
                key={interest} type="button"
                className={`interest-chip ${isSelected ? 'chip-selected' : ''}`}
                onClick={() => toggleInterest(interest)} disabled={disabled} aria-pressed={isSelected}
              >
                {interest}
              </button>
            );
          })}
        </div>
      </div>

      <Button variant="primary" type="submit" disabled={disabled} className="btn-plan-cta">
        {disabled ? (
          <>
            <Loader2 className="spinner-icon" size={18} />
            <span>Researching & Planning...</span>
          </>
        ) : (
          <>
            <Sparkles size={18} />
            <span>Plan my trip</span>
          </>
        )}
      </Button>
    </form>
  );
}
