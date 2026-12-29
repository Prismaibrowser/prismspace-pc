/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useState, useEffect, useRef } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Check, CornerDownLeft, ListChecks, Plus, Trash2, X } from 'lucide-react';
import { TodoIcon } from './ToolIcons';
import {
  getAllTodos,
  addTodo,
  updateTodo,
  deleteTodo,
  deleteCompletedTodos,
  getTodoStats,
  type Todo,
} from '@/lib/indexeddb/todo-db';

interface TodoPanelProps {
  onClose: () => void;
}

type FilterType = 'all' | 'pending' | 'completed';
type PriorityType = 'low' | 'medium' | 'high';

const PRIORITY_META: Record<
  PriorityType,
  { label: string; dot: string; activeText: string; activeBg: string; ring: string }
> = {
  low: {
    label: 'Low',
    dot: 'bg-sky-400',
    activeText: 'text-sky-300',
    activeBg: 'bg-sky-500/12',
    ring: 'border-sky-400/30',
  },
  medium: {
    label: 'Medium',
    dot: 'bg-amber-400',
    activeText: 'text-amber-300',
    activeBg: 'bg-amber-500/12',
    ring: 'border-amber-400/30',
  },
  high: {
    label: 'High',
    dot: 'bg-rose-400',
    activeText: 'text-rose-300',
    activeBg: 'bg-rose-500/12',
    ring: 'border-rose-400/30',
  },
};

export function TodoPanel({ onClose }: TodoPanelProps) {
  const [todos, setTodos] = useState<Todo[]>([]);
  const [newTodoText, setNewTodoText] = useState('');
  const [filter, setFilter] = useState<FilterType>('all');
  const [selectedPriority, setSelectedPriority] = useState<PriorityType>('medium');
  const [stats, setStats] = useState({ total: 0, completed: 0, pending: 0, high: 0, medium: 0, low: 0 });
  const [loading, setLoading] = useState(true);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void loadTodos();
  }, []);

  const loadTodos = async () => {
    try {
      const [allTodos, todoStats] = await Promise.all([
        getAllTodos(),
        getTodoStats(),
      ]);
      setTodos(allTodos);
      setStats(todoStats);
    } catch (error) {
      console.error('Failed to load todos:', error);
    } finally {
      setLoading(false);
    }
  };

  const handleAddTodo = async () => {
    const text = newTodoText.trim();
    if (!text) return;

    try {
      const newTodo = await addTodo({
        text,
        completed: false,
        priority: selectedPriority,
      });
      setTodos((prev) => [newTodo, ...prev]);
      setStats((prev) => ({
        ...prev,
        total: prev.total + 1,
        pending: prev.pending + 1,
        [selectedPriority]: prev[selectedPriority] + 1,
      }));
      setNewTodoText('');
      inputRef.current?.focus();
    } catch (error) {
      console.error('Failed to add todo:', error);
    }
  };

  const handleToggleTodo = async (id: string, completed: boolean) => {
    try {
      await updateTodo(id, { completed: !completed });
      setTodos((prev) =>
        prev.map((t) => (t.id === id ? { ...t, completed: !completed, updatedAt: Date.now() } : t)),
      );
      setStats((prev) => ({
        ...prev,
        completed: completed ? prev.completed - 1 : prev.completed + 1,
        pending: completed ? prev.pending + 1 : prev.pending - 1,
      }));
    } catch (error) {
      console.error('Failed to toggle todo:', error);
    }
  };

  const handleDeleteTodo = async (id: string, priority: PriorityType, completed: boolean) => {
    try {
      await deleteTodo(id);
      setTodos((prev) => prev.filter((t) => t.id !== id));
      setStats((prev) => ({
        ...prev,
        total: prev.total - 1,
        [completed ? 'completed' : 'pending']: prev[completed ? 'completed' : 'pending'] - 1,
        [priority]: prev[priority] - 1,
      }));
    } catch (error) {
      console.error('Failed to delete todo:', error);
    }
  };

  const handleClearCompleted = async () => {
    try {
      const count = await deleteCompletedTodos();
      if (count > 0) {
        await loadTodos();
      }
    } catch (error) {
      console.error('Failed to clear completed todos:', error);
    }
  };

  const filteredTodos = todos.filter((todo) => {
    if (filter === 'completed') return todo.completed;
    if (filter === 'pending') return !todo.completed;
    return true;
  });

  const canSubmit = Boolean(newTodoText.trim());

  return (
    <div className="relative flex h-full flex-col overflow-hidden bg-[#0c0f15] font-sans text-slate-100">
      {/* Header */}
      <header className="flex items-center justify-between gap-3 px-5 pt-4 pb-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-[#00df81]">
            <TodoIcon size={17} />
          </div>
          <div className="min-w-0">
            <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-white leading-tight">
              To-Do List
            </h2>
            <p className="mt-0.5 text-xs text-slate-400 tabular-nums">
              {stats.total === 0
                ? 'Ready for your next task'
                : `${stats.pending} active · ${stats.completed} completed`}
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={onClose}
          title="Close to-do list"
          aria-label="Close to-do list"
          className="flex size-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
        >
          <X className="size-4" />
        </button>
      </header>

      {/* Compact Composer */}
      <div className="px-5 pb-3">
        <div className="rounded-xl bg-white/[0.035] p-2.5 transition-colors focus-within:bg-white/[0.05] focus-within:ring-1 focus-within:ring-[#00df81]/45">
          <div className="flex items-center gap-2">
            <input
              ref={inputRef}
              type="text"
              value={newTodoText}
              onChange={(e) => setNewTodoText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleAddTodo();
              }}
              placeholder="Write a task…"
              aria-label="New task title"
              className="min-w-0 flex-1 bg-transparent px-1.5 py-1 text-[13.5px] text-white placeholder:text-slate-500 outline-none"
            />
            <button
              type="button"
              onClick={() => void handleAddTodo()}
              disabled={!canSubmit}
              title="Add task (Enter)"
              aria-label="Add task"
              className={`inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium transition-colors ${
                canSubmit
                  ? 'bg-[#00df81] text-[#05180d] hover:bg-[#19e891] cursor-pointer active:scale-[0.98]'
                  : 'bg-white/[0.05] text-slate-500 cursor-not-allowed'
              }`}
            >
              <Plus className="size-3.5" strokeWidth={2.25} />
              <span>Add</span>
            </button>
          </div>

          <div className="mt-2 flex items-center justify-between gap-2 pt-1.5 border-t border-white/[0.05]">
            <div className="flex items-center gap-1" role="radiogroup" aria-label="Task priority">
              {(['low', 'medium', 'high'] as PriorityType[]).map((priority) => {
                const meta = PRIORITY_META[priority];
                const isSelected = selectedPriority === priority;
                return (
                  <button
                    key={priority}
                    type="button"
                    role="radio"
                    aria-checked={isSelected}
                    onClick={() => setSelectedPriority(priority)}
                    className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11.5px] font-medium transition-colors cursor-pointer ${
                      isSelected
                        ? `${meta.activeBg} ${meta.ring} ${meta.activeText}`
                        : 'border-transparent text-slate-400 hover:bg-white/[0.05] hover:text-slate-200'
                    }`}
                  >
                    <span
                      className={`size-1.5 rounded-full ${meta.dot} ${isSelected ? 'opacity-100' : 'opacity-45'}`}
                      aria-hidden="true"
                    />
                    {meta.label}
                  </button>
                );
              })}
            </div>

            <span className="hidden sm:inline-flex items-center gap-1 text-[11px] text-slate-500">
              <CornerDownLeft className="size-3" />
              Enter
            </span>
          </div>
        </div>
      </div>

      {/* Filter Strip */}
      <div className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-5 pb-2.5">
        <div className="flex items-center gap-1 rounded-lg bg-white/[0.03] p-0.5" role="tablist" aria-label="Task filter">
          {(
            [
              { id: 'all', label: 'All', count: stats.total },
              { id: 'pending', label: 'Active', count: stats.pending },
              { id: 'completed', label: 'Done', count: stats.completed },
            ] as const
          ).map((item) => {
            const active = filter === item.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setFilter(item.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-white/[0.09] text-white'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                <span>{item.label}</span>
                {item.count > 0 && (
                  <span
                    className={`font-mono text-[10.5px] tabular-nums ${
                      active ? 'text-[#00df81]' : 'text-slate-500'
                    }`}
                  >
                    {item.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        {stats.completed > 0 && (
          <button
            type="button"
            onClick={() => void handleClearCompleted()}
            className="rounded-md px-2 py-1 text-xs font-medium text-rose-300/80 transition-colors hover:bg-rose-500/12 hover:text-rose-200 cursor-pointer"
          >
            Clear done
          </button>
        )}
      </div>

      {/* Task List */}
      <div className="flex-1 overflow-y-auto px-3 py-2">
        {loading ? (
          <div className="flex h-full items-center justify-center text-xs text-slate-500">
            Loading tasks…
          </div>
        ) : filteredTodos.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center px-6 py-8 text-center">
            <div className="mb-3 flex size-11 items-center justify-center rounded-xl bg-white/[0.04] text-slate-400">
              <ListChecks className="size-5" strokeWidth={1.75} />
            </div>
            <p className="text-sm font-medium text-slate-200">
              {filter === 'completed'
                ? 'No completed tasks yet'
                : filter === 'pending'
                ? 'Everything caught up'
                : 'No tasks on your list'}
            </p>
            <p className="mt-1 max-w-[260px] text-xs leading-relaxed text-slate-500">
              {todos.length === 0
                ? 'Add a task in the bar above and pick Low, Medium, or High priority.'
                : 'Switch filters above or add another task to stay on track.'}
            </p>
            {todos.length === 0 && (
              <div className="mt-4 flex flex-wrap justify-center gap-1.5">
                {['Review inbox', 'Outline today’s priorities'].map((sample) => (
                  <button
                    key={sample}
                    type="button"
                    onClick={() => {
                      setNewTodoText(sample);
                      inputRef.current?.focus();
                    }}
                    className="rounded-lg bg-white/[0.04] px-2.5 py-1 text-[11.5px] text-slate-400 transition-colors hover:bg-white/[0.08] hover:text-slate-200 cursor-pointer"
                  >
                    + {sample}
                  </button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div className="divide-y divide-white/[0.045]">
            <AnimatePresence mode="popLayout" initial={false}>
              {filteredTodos.map((todo) => {
                const meta = PRIORITY_META[todo.priority];
                return (
                  <motion.div
                    key={todo.id}
                    layout
                    initial={{ opacity: 0, y: -6 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, x: -12 }}
                    transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                    className="group flex items-center gap-3 rounded-lg px-2.5 py-2.5 transition-colors hover:bg-white/[0.03]"
                  >
                    <button
                      type="button"
                      role="checkbox"
                      aria-checked={todo.completed}
                      aria-label={`Mark "${todo.text}" as ${todo.completed ? 'incomplete' : 'complete'}`}
                      onClick={() => void handleToggleTodo(todo.id, todo.completed)}
                      className={`flex size-[18px] shrink-0 items-center justify-center rounded-[5px] border transition-all cursor-pointer active:scale-95 ${
                        todo.completed
                          ? 'border-[#00df81] bg-[#00df81] text-[#05180d]'
                          : 'border-white/20 bg-transparent text-transparent hover:border-[#00df81]/60 hover:bg-[#00df81]/8'
                      }`}
                    >
                      <Check className="size-3" strokeWidth={2.75} />
                    </button>

                    <span
                      className={`min-w-0 flex-1 text-[13.5px] leading-snug break-words transition-colors ${
                        todo.completed ? 'text-slate-500 line-through' : 'text-slate-100'
                      }`}
                    >
                      {todo.text}
                    </span>

                    <span
                      className={`inline-flex shrink-0 items-center gap-1.5 text-[11px] font-medium ${
                        todo.completed ? 'text-slate-600' : 'text-slate-400'
                      }`}
                      title={`${meta.label} priority`}
                    >
                      <span
                        className={`size-1.5 rounded-full ${meta.dot} ${todo.completed ? 'opacity-30' : 'opacity-90'}`}
                        aria-hidden="true"
                      />
                      <span className="hidden sm:inline">{meta.label}</span>
                    </span>

                    <button
                      type="button"
                      onClick={() => void handleDeleteTodo(todo.id, todo.priority, todo.completed)}
                      aria-label={`Delete task "${todo.text}"`}
                      title="Delete task"
                      className="flex size-7 shrink-0 items-center justify-center rounded-md text-rose-300/70 opacity-75 sm:opacity-0 transition-all hover:bg-rose-500/12 hover:text-rose-200 group-hover:opacity-100 focus-visible:opacity-100 cursor-pointer"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </motion.div>
                );
              })}
            </AnimatePresence>
          </div>
        )}
      </div>
    </div>
  );
}
