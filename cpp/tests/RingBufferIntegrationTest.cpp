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
  uint64_t filled_blocks = 0;
  WriterStats stats;
  {
    StreamWriter writer(config.key, "test", heap_bytes);
    ASSERT_EQ(writer.get_heaps_per_block(), heaps_per_block);
    std::thread thread([&] {
      stats = writer.run("HDR_SIZE 4096\nNCHAN 192\n", total_heaps,
                         [&](char* buf, uint64_t n) {
                           filled_blocks++;
                           std::memset(buf, 'x', n * heap_bytes);
                         },
                         std::chrono::steady_clock::now(), std::chrono::duration<double>(0), stop);
    });

    const auto result = read_stream(config.key);
    thread.join();

    EXPECT_NE(result.header.find("NCHAN 192"), std::string::npos);
    EXPECT_EQ(result.bytes, total_heaps * heap_bytes);
    EXPECT_EQ(result.blocks, 6U);
    EXPECT_EQ(result.first_bytes, "xxxxxxxx");
  }
  EXPECT_EQ(stats.blocks, 6U);
  EXPECT_EQ(stats.bytes, total_heaps * heap_bytes);
  EXPECT_EQ(filled_blocks, config.nbufs); // only the first pass is filled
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

TEST(RingBufferIntegrationTest, parse_key_accepts_hex) // NOLINT
{
  EXPECT_EQ(parse_key("a010"), 0xa010);
  EXPECT_THROW(parse_key("zz"), std::invalid_argument);
}
