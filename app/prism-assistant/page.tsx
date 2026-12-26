/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import type { Metadata } from 'next';
import { PrismFloatingAssistant } from '@/components/PrismFloatingAssistant';

export const metadata: Metadata = {
  title: 'Prism Assistant',
  robots: { index: false, follow: false },
};

export default function PrismAssistantPage() {
  return <PrismFloatingAssistant standaloneWindow />;
}

