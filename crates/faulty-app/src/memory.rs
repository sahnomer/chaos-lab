//! Memory faults. All allocations are *touched* (filled with a non-zero byte) so they count
//! towards RSS / `container_memory_working_set_bytes` instead of staying lazily mapped.

use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};

/// Allocates `bytes` and writes every page so the kernel actually backs it.
pub fn allocate_touched(bytes: usize) -> Vec<u8> {
    vec![0x5A; bytes]
}

/// An "unbounded cache": the classic production leak. Entries are never evicted.
#[derive(Debug, Default)]
pub struct LeakyCache {
    entries: Mutex<Vec<Box<[u8]>>>,
    bytes: AtomicU64,
    len: AtomicU64,
}

impl LeakyCache {
    pub fn new() -> Self {
        Self::default()
    }

    /// Adds an entry of `bytes` bytes. Zero is a no-op.
    pub fn leak(&self, bytes: u64) {
        if bytes == 0 {
            return;
        }
        let entry =
            allocate_touched(usize::try_from(bytes).unwrap_or(usize::MAX)).into_boxed_slice();
        self.entries
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .push(entry);
        self.bytes.fetch_add(bytes, Ordering::Relaxed);
        self.len.fetch_add(1, Ordering::Relaxed);
    }

    pub fn bytes(&self) -> u64 {
        self.bytes.load(Ordering::Relaxed)
    }

    pub fn len(&self) -> u64 {
        self.len.load(Ordering::Relaxed)
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Drops everything (the "restart without restarting" button for demos).
    pub fn clear(&self) {
        self.entries
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
            .clear();
        self.bytes.store(0, Ordering::Relaxed);
        self.len.store(0, Ordering::Relaxed);
    }
}

/// Resident set size of this process, from `/proc/self/statm` (Linux only).
pub fn resident_memory_bytes() -> Option<u64> {
    let statm = std::fs::read_to_string("/proc/self/statm").ok()?;
    let resident_pages: u64 = statm.split_whitespace().nth(1)?.parse().ok()?;
    // 4 KiB pages on every platform we ship (amd64 / arm64 with 4K kernels, incl. EKS AL2023).
    Some(resident_pages * 4096)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cache_grows_and_clears() {
        let c = LeakyCache::new();
        c.leak(0);
        assert!(c.is_empty());
        c.leak(1024);
        c.leak(2048);
        assert_eq!((c.len(), c.bytes()), (2, 3072));
        c.clear();
        assert_eq!((c.len(), c.bytes()), (0, 0));
    }

    #[test]
    fn touched_allocation_is_filled() {
        let v = allocate_touched(10_000);
        assert_eq!(v.len(), 10_000);
        assert!(v.iter().all(|&b| b == 0x5A));
    }
}
