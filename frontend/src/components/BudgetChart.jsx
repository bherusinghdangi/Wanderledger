import React from 'react';
import {
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell,
  Tooltip,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
} from 'recharts';
import { Card } from './ui/Card';

const PALETTE = ['#38A9DB', '#FF007F', '#7FD1F0', '#FF80BF', '#5B6B85'];
const PATTERNS = ['●', '■', '▲', '◆', '✦'];

export function BudgetChart({ summary, currency = 'USD' }) {
  if (!summary) return null;

  const categoryEntries = summary.by_category || {};
  const dayEntries = summary.by_day || {};

  const pieData = Object.entries(categoryEntries)
    .map(([cat, val], idx) => {
      const num = parseFloat(val) || 0;
      const formatted = cat.charAt(0).toUpperCase() + cat.slice(1);
      return {
        name: formatted,
        value: Math.round(num * 100) / 100,
        color: PALETTE[idx % PALETTE.length],
        symbol: PATTERNS[idx % PATTERNS.length],
      };
    })
    .filter((i) => i.value > 0);

  const barData = Object.entries(dayEntries)
    .sort(([a], [b]) => Number(a) - Number(b))
    .map(([dayNum, val]) => ({
      day: `Day ${dayNum}`,
      amount: Math.round((parseFloat(val) || 0) * 100) / 100,
    }));

  const formatCurrency = (val) => `${currency} ${Number(val).toFixed(2)}`;

  return (
    <div className="budget-charts-wrapper">
      <Card className="chart-card">
        <h3 className="chart-title">Spend by Category (Donut)</h3>
        {pieData.length === 0 ? (
          <p className="no-chart-data">No categorized spend recorded</p>
        ) : (
          <>
            <div className="chart-container">
              <ResponsiveContainer width="100%" height={220}>
                <PieChart margin={{ top: 0, right: 0, bottom: 0, left: 0 }}>
                  <Pie
                    data={pieData}
                    cx="50%"
                    cy="50%"
                    innerRadius={50}
                    outerRadius={80}
                    dataKey="value"
                    paddingAngle={3}
                    isAnimationActive={false}
                  >
                    {pieData.map((entry, index) => (
                      <Cell key={`cell-${index}`} fill={entry.color} stroke="#1C1C24" strokeWidth={2} />
                    ))}
                  </Pie>
                  <Tooltip
                    contentStyle={{ backgroundColor: '#1C1C24', borderColor: '#2A2A35', borderRadius: '8px' }}
                    itemStyle={{ color: '#F5F5F7' }}
                    formatter={(val) => [formatCurrency(val), 'Cost']}
                  />
                </PieChart>
              </ResponsiveContainer>
            </div>
            {/* Pattern/Symbol Legend so color is never the only signal */}
            <div className="chart-legend-grid">
              {pieData.map((item) => (
                <div key={item.name} className="legend-row">
                  <span className="legend-symbol" style={{ color: item.color }}>{item.symbol}</span>
                  <span className="legend-name">{item.name}</span>
                  <span className="legend-val">{formatCurrency(item.value)}</span>
                </div>
              ))}
            </div>
          </>
        )}
      </Card>

      <Card className="chart-card">
        <h3 className="chart-title">Daily Expenditure (Bar)</h3>
        {barData.length === 0 ? (
          <p className="no-chart-data">No daily costs recorded</p>
        ) : (
          <div className="chart-container">
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={barData} margin={{ top: 12, right: 12, left: 8, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#2A2A35" />
                <XAxis dataKey="day" stroke="#A1A1B0" tickLine={false} />
                <YAxis
                  stroke="#A1A1B0"
                  tickLine={false}
                  width={78}
                  tickFormatter={(val) => `${currency} ${val}`}
                />
                <Tooltip
                  contentStyle={{ backgroundColor: '#1C1C24', borderColor: '#2A2A35', borderRadius: '8px' }}
                  itemStyle={{ color: '#F5F5F7' }}
                  formatter={(val) => [formatCurrency(val), 'Daily Cost']}
                />
                <Bar dataKey="amount" fill="#38A9DB" radius={[6, 6, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </Card>
    </div>
  );
}
