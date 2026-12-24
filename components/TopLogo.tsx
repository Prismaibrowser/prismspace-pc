/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import Image from 'next/image';
import Link from 'next/link';
import { motion } from 'motion/react';

export function TopLogo() {
  return (
    <motion.div
      className="fixed top-6 left-6 sm:top-[30px] sm:left-[40px] flex items-center z-[100] select-none"
      initial={{ opacity: 0, y: -20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
    >
      <Link
        href="/"
        className="flex items-center group cursor-pointer rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
        title="PrismSpace"
        aria-label="PrismSpace Home"
      >
        <Image
          src="/Logo/new_logo_wide.png"
          alt="PrismSpace"
          width={160}
          height={38}
          priority
          className="h-[32px] sm:h-[36px] w-auto object-contain transition-all duration-300 group-hover:scale-105 group-hover:brightness-110 drop-shadow-[0_2px_12px_rgba(0,0,0,0.6)]"
        />
      </Link>
    </motion.div>
  );
}
