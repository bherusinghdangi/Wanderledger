import React, { useState } from 'react';
import { Send, MessageSquarePlus, Sparkles } from 'lucide-react';
import { Card } from './ui/Card';
import { Button } from './ui/Button';

export function FollowUp({ onSendChat, disabled, tripId }) {
  const [message, setMessage] = useState('');

  if (!tripId) return null;

  const handleSubmit = (e) => {
    e.preventDefault();
    const trimmed = message.trim();
    if (!trimmed || disabled) return;
    onSendChat(trimmed);
    setMessage('');
  };

  const handleQuickPrompt = (promptText) => {
    if (disabled) return;
    onSendChat(promptText);
  };

  return (
    <Card className="followup-card">
      <div className="followup-header">
        <div className="followup-title-wrap">
          <MessageSquarePlus size={16} className="icon-cerulean" />
          <h3 className="followup-title">Refine &amp; Adjust Itinerary</h3>
        </div>
        <p className="followup-subtitle">
          Ask the agent to swap activities, tighten the budget, or change lodging.
        </p>
      </div>

      <div className="suggestions-row">
        <button
          type="button"
          className="chip-suggestion"
          disabled={disabled}
          onClick={() => handleQuickPrompt('Find cheaper lodging to lower total cost.')}
        >
          <Sparkles size={12} />
          <span>Lower lodging cost</span>
        </button>
        <button
          type="button"
          className="chip-suggestion"
          disabled={disabled}
          onClick={() => handleQuickPrompt('Add more historical landmarks and walking tours.')}
        >
          <Sparkles size={12} />
          <span>Add historical tours</span>
        </button>
        <button
          type="button"
          className="chip-suggestion"
          disabled={disabled}
          onClick={() => handleQuickPrompt('Optimize day 2 for culinary experiences and cafes.')}
        >
          <Sparkles size={12} />
          <span>Focus on dining</span>
        </button>
      </div>

      <form onSubmit={handleSubmit} className="followup-form">
        <textarea
          rows={3}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          placeholder="e.g. Can you find a cheaper hotel for Day 1 and add an art museum in the morning?"
          disabled={disabled}
          className="followup-textarea"
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              handleSubmit(e);
            }
          }}
        />
        <div className="followup-form-footer">
          <span className="key-hint">Press Enter to send</span>
          <Button
            type="submit"
            variant="secondary"
            disabled={disabled || !message.trim()}
            className="btn-send-chat"
          >
            <Send size={13} />
            <span>{disabled ? 'Updating...' : 'Send Edit'}</span>
          </Button>
        </div>
      </form>
    </Card>
  );
}
