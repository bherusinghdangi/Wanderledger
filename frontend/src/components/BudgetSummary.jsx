import React from 'react';
import { AlertTriangle, CheckCircle2, Info, Scale } from 'lucide-react';
import { Card } from './ui/Card';

export function BudgetSummary({ summary, verdict, currency = 'USD', budget }) {
  if (!summary) return null;

  const totalNum = parseFloat(summary.total || 0);
  const verifiedNum = parseFloat(summary.verified_total || 0);
  const estimatedNum = parseFloat(summary.estimated_total || 0);
  const budgetNum = parseFloat(budget || 0);

  const pricedCount = Number(summary.priced_count || 0);
  const unpricedCount = Number(summary.unpriced_count || 0);
  const totalItems = pricedCount + unpricedCount;
  const isOverBudget = verdict ? !verdict.within_budget : false;

  const formatMoney = (amount) => {
    try {
      return new Intl.NumberFormat(undefined, {
        style: 'currency',
        currency: currency || 'USD',
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(amount || 0);
    } catch (_) {
      return `${currency} ${(amount || 0).toFixed(2)}`;
    }
  };

  const progressPercent = budgetNum > 0 ? Math.min(100, Math.round((totalNum / budgetNum) * 100)) : 0;

  return (
    <Card className="budget-summary-card">
      <div className="budget-summary-top">
        <div>
          <span className="summary-eyebrow">Calculated Total</span>
          <div className="summary-large-total">{formatMoney(totalNum)}</div>
          <span className="summary-priced-count">Priced {pricedCount} of {totalItems} items</span>
        </div>

        <div className="verdict-tag-wrap">
          {isOverBudget ? (
            <div className="verdict-tag tag-over">
              <AlertTriangle size={15} />
              <span>Over budget by {formatMoney(parseFloat(verdict?.over_by || 0))}</span>
            </div>
          ) : unpricedCount > 0 ? (
            <div className="verdict-tag tag-partial">
              <Info size={15} />
              <span>Within budget so far, {unpricedCount} items unpriced</span>
            </div>
          ) : (
            <div className="verdict-tag tag-under">
              <CheckCircle2 size={15} />
              <span>Within budget ({formatMoney(parseFloat(verdict?.remaining || 0))} remaining)</span>
            </div>
          )}
        </div>
      </div>

      {budgetNum > 0 && (
        <div className="budget-progress-section">
          <div className="progress-labels">
            <span>Spend: {formatMoney(totalNum)}</span>
            <span>Target Budget: {formatMoney(budgetNum)}</span>
          </div>
          <div className="progress-bar-track">
            <div
              className={`progress-bar-fill ${isOverBudget ? 'fill-danger' : 'fill-cerulean'}`}
              style={{ width: `${progressPercent}%` }}
              role="progressbar"
              aria-valuenow={progressPercent}
              aria-valuemin="0"
              aria-valuemax="100"
            />
          </div>
        </div>
      )}

      {unpricedCount > 0 && (
        <div className="honesty-lower-bound-box">
          <Scale size={16} className="icon-warning" />
          <div className="honesty-text">
            <strong>This total covers {pricedCount} of {totalItems} items, so it is a lower bound.</strong>
            <span>
              {unpricedCount} item{unpricedCount > 1 ? 's' : ''} lacked verifiable live web quotes. Unquoted items are omitted from calculated totals.
            </span>
          </div>
        </div>
      )}

      <div className="summary-stats-grid">
        <div className="stat-col">
          <span className="stat-sub">Verified (web)</span>
          <span className="stat-val text-success">{formatMoney(verifiedNum)}</span>
        </div>
        <div className="stat-col">
          <span className="stat-sub">AI Estimates</span>
          <span className="stat-val text-warning">{formatMoney(estimatedNum)}</span>
        </div>
        <div className="stat-col">
          <span className="stat-sub">Quote Coverage</span>
          <span className="stat-val">{summary.coverage_pct || '0'}%</span>
        </div>
      </div>
    </Card>
  );
}
