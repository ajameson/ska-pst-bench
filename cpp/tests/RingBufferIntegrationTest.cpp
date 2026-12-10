/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 *
 * Creates real SysV shared-memory ring buffers, streams through them with
 * StreamWriter and reads them back as dspsr would.
 */

#include "ska/pst/bench/RingBuffer.h"
#include "ska/pst/bench/StreamWriter.h"

#include <dada_hdu.h>
#include <ipcio.h>
#include <sys/shm.h>
#include <unistd.h>

#include <gtest/gtest.h>

#include <atomic>
#include <cstring>
#include <string>
#include <thread>

using namespace ska::pst::bench;

namespace {

  // Unique per process so parallel test runs do not collide
  key_t test_key()
  {
    static constexpr key_t base = 0xb000;
    static constexpr key_t span = 0x0ff0;
    return base + ((static_cast<key_t>(getpid()) * 2) % span); // NOLINT
  }

  struct ReadResult
  {
    std::string header;
    uint64_t bytes{0};
    uint64_t blocks{0};
    std::string first_bytes;
    std::string last_bytes;
  };

  // Read a whole stream (header + data until end-of-data) like a DADA client
  ReadResult read_stream(key_t key)
  {
    ReadResult result;
    dada_hdu_t* hdu = dada_hdu_create(nullptr);
    dada_hdu_set_key(hdu, key);
    EXPECT_EQ(dada_hdu_connect(hdu), 0);
    EXPECT_EQ(dada_hdu_lock_read(hdu), 0);

    uint64_t hdr_bytes = 0;
    const char* hdr = ipcbuf_get_next_read(hdu->header_block, &hdr_bytes);
    result.header = std::string(hdr);
    ipcbuf_mark_cleared(hdu->header_block);

    auto* data_block = reinterpret_cast<ipcbuf_t*>(hdu->data_block);
    while (!ipcbuf_eod(data_block))
    {
      uint64_t nbytes = 0;
      uint64_t block_id = 0;
      const char* buf = ipcio_open_block_read(hdu->data_block, &nbytes, &block_id);
      if (buf == nullptr)
      {
        break;
      }
      if (result.blocks == 0)
      {
        result.first_bytes.assign(buf, std::min<uint64_t>(nbytes, 8)); // NOLINT
      }
      if (nbytes > 0)
      {
        result.last_bytes.assign(buf, std::min<uint64_t>(nbytes, 8)); // NOLINT
      }
      result.bytes += nbytes;
      result.blocks += (nbytes > 0) ? 1 : 0;
      ipcio_close_block_read(hdu->data_block, nbytes);
    }
    dada_hdu_unlock_read(hdu);
    dada_hdu_disconnect(hdu);
    dada_hdu_destroy(hdu);
    return result;
  }

} // namespace

TEST(RingBufferIntegrationTest, writes_whole_and_partial_blocks_then_eod) // NOLINT
{
  static constexpr uint64_t heap_bytes = 416;
  static constexpr uint64_t heaps_per_block = 4;
  static constexpr uint64_t total_heaps = 4 * 5 + 3; // ends with a partial block

  RingBufferConfig config;
  config.key = test_key();
  config.nbufs = 3; // fewer than the number of blocks, so the ring wraps
  config.bufsz = heap_bytes * heaps_per_block;
  config.hdr_bufsz = 4096; // NOLINT
  RingBuffer ring(config);

  std::atomic<bool> stop{false};
  uint64_t filled_buffers = 0;
  WriterStats stats;
  {
    StreamWriter writer(config.key, "test", heap_bytes);
    ASSERT_EQ(writer.get_heaps_per_block(), heaps_per_block);

    // every buffer of the ring is filled before the header exists
    writer.prefill([&](char* buf, uint64_t n) {
      EXPECT_EQ(n, heaps_per_block);
      filled_buffers++;
      std::memset(buf, 'x', n * heap_bytes);
    });
    EXPECT_EQ(filled_buffers, config.nbufs);
    writer.write_header("HDR_SIZE 4096\nNCHAN 192\n");

    std::thread thread([&] {
      stats = writer.run(total_heaps, std::chrono::steady_clock::now(), std::chrono::duration<double>(0), stop);
    });

    const auto result = read_stream(config.key);
    thread.join();

    EXPECT_NE(result.header.find("NCHAN 192"), std::string::npos);
    EXPECT_EQ(result.bytes, total_heaps * heap_bytes);
    EXPECT_EQ(result.blocks, 6U);
    EXPECT_EQ(result.first_bytes, "xxxxxxxx");
    EXPECT_EQ(result.last_bytes, "xxxxxxxx"); // blocks after the first pass of the ring keep the content
  }
  EXPECT_EQ(stats.blocks, 6U);
  EXPECT_EQ(stats.bytes, total_heaps * heap_bytes);
}

TEST(RingBufferIntegrationTest, enforces_prefill_header_run_order) // NOLINT
{
  RingBufferConfig config;
  config.key = test_key();
  config.nbufs = 2;
  config.bufsz = 416 * 2; // NOLINT
  config.hdr_bufsz = 4096; // NOLINT
  RingBuffer ring(config);

  std::atomic<bool> stop{false};
  StreamWriter writer(config.key, "test", 416); // NOLINT
  EXPECT_THROW(writer.run(1, std::chrono::steady_clock::now(), std::chrono::duration<double>(0), stop),
               std::logic_error);
  writer.write_header("HDR_SIZE 4096\n");
  EXPECT_THROW(writer.prefill([](char*, uint64_t) {}), std::logic_error);
}

TEST(RingBufferIntegrationTest, rejects_blocks_that_are_not_whole_heaps) // NOLINT
{
  RingBufferConfig config;
  config.key = test_key();
  config.nbufs = 2;
  config.bufsz = 1000; // NOLINT
  config.hdr_bufsz = 4096; // NOLINT
  RingBuffer ring(config);
  EXPECT_THROW(StreamWriter(config.key, "test", 416), std::runtime_error); // NOLINT
}

TEST(RingBufferIntegrationTest, destructor_removes_the_ring) // NOLINT
{
  RingBufferConfig config;
  config.key = test_key();
  config.bufsz = 4096; // NOLINT
  config.hdr_bufsz = 4096; // NOLINT
  {
    RingBuffer ring(config);
  }
  EXPECT_FALSE(RingBuffer::destroy_existing(config.key));
}

TEST(RingBufferIntegrationTest, rings_are_locked_by_default) // NOLINT
{
  RingBufferConfig config;
  EXPECT_TRUE(config.lock);
  EXPECT_TRUE(config.page);

  config.key = test_key();
  config.nbufs = 2;
  config.bufsz = 4096; // NOLINT
  config.hdr_bufsz = 4096; // NOLINT
  RingBuffer ring(config);

  // inspect the ring as a separate client would see it
  ipcbuf_t view = IPCBUF_INIT;
  ASSERT_EQ(ipcbuf_connect(&view, config.key), 0);
  for (uint64_t ibuf = 0; ibuf < config.nbufs; ibuf++)
  {
    struct shmid_ds info{};
    ASSERT_EQ(shmctl(view.shmid[ibuf], IPC_STAT, &info), 0); // NOLINT
    EXPECT_TRUE(info.shm_perm.mode & SHM_LOCKED) << "buffer " << ibuf << " is not locked";
  }
  ipcbuf_disconnect(&view);
}

TEST(RingBufferIntegrationTest, parse_key_accepts_hex) // NOLINT
{
  EXPECT_EQ(parse_key("a010"), 0xa010);
  EXPECT_THROW(parse_key("zz"), std::invalid_argument);
}
