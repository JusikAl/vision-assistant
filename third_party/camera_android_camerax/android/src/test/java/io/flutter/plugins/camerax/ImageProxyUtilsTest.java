// Copyright 2013 The Flutter Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

package io.flutter.plugins.camerax;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import androidx.camera.core.ImageProxy.PlaneProxy;
import java.nio.BufferUnderflowException;
import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.List;
import org.junit.Test;
import org.mockito.Mockito;

public class ImageProxyUtilsTest {

  @Test
  public void planesToNV21_throwsExceptionForNonNV21Layout() {
    int width = 4;
    int height = 2;
    byte[] y = new byte[] {0, 1, 2, 3, 4, 5, 6, 7};

    // U and V planes are not in NV21 layout because the 2 ending
    // bytes of the U plane does not overlap with the two
    // starting bytes of the V plane.
    byte[] u = new byte[] {20, 20, 20, 20};
    byte[] v = new byte[] {30, 30, 30, 30};

    PlaneProxy yPlane = mockPlaneProxyWithData(y);
    PlaneProxy uPlane = mockPlaneProxyWithData(u);
    PlaneProxy vPlane = mockPlaneProxyWithData(v);

    List<PlaneProxy> planes = Arrays.asList(yPlane, uPlane, vPlane);

    assertThrows(
        BufferUnderflowException.class, () -> ImageProxyUtils.planesToNV21(planes, width, height));
  }

  @Test
  public void planesToNV21_returnsExpectedBufferWhenPlanesAreNV21Compatible() {
    int width = 4;
    int height = 2;

    // Y plane.
    byte[] y = new byte[] {0, 1, 2, 3, 4, 5, 6, 7};
    PlaneProxy yPlane = mockPlaneProxyWithData(y);
    when(yPlane.getPixelStride()).thenReturn(1);
    when(yPlane.getRowStride()).thenReturn(width);

    // U and V planes in NV21 format. Both have 2 bytes that are overlapping (5, 7).
    ByteBuffer vBuffer = ByteBuffer.wrap(new byte[] {9, 5, 7});
    ByteBuffer uBuffer = ByteBuffer.wrap(new byte[] {5, 7, 33});

    PlaneProxy uPlane = Mockito.mock(PlaneProxy.class);
    PlaneProxy vPlane = Mockito.mock(PlaneProxy.class);

    Mockito.when(uPlane.getBuffer()).thenReturn(uBuffer);
    Mockito.when(vPlane.getBuffer()).thenReturn(vBuffer);

    // Set pixelStride and rowStride for UV planes to trigger NV21 shortcut
    Mockito.when(uPlane.getPixelStride()).thenReturn(2);
    Mockito.when(uPlane.getRowStride()).thenReturn(width);
    Mockito.when(vPlane.getPixelStride()).thenReturn(2);
    Mockito.when(vPlane.getRowStride()).thenReturn(width);

    List<PlaneProxy> planes = Arrays.asList(yPlane, uPlane, vPlane);

    ByteBuffer nv21Buffer = ImageProxyUtils.planesToNV21(planes, width, height);
    byte[] nv21 = new byte[nv21Buffer.remaining()];
    nv21Buffer.get(nv21);

    // The planesToNV21 method copies:
    // 1. All of the Y plane bytes.
    // 2. The first byte of the V plane.
    // 3. The first three (2 * 8 / 4 - 1) bytes of the U plane.
    byte[] expected =
        new byte[] {
          0,
          1,
          2,
          3,
          4,
          5,
          6,
          7, // Y
          9,
          5,
          7,
          33 // V0, U0, U1, U2
        };

    assertArrayEquals(expected, nv21);
  }

  @Test
  public void areUVPlanesNV21_handlesVBufferAtLimitGracefully() {
    int width = 1280;
    int height = 720;

    // --- Mock Y plane ---
    byte[] yData = new byte[width * height];
    PlaneProxy yPlane = mock(PlaneProxy.class);
    ByteBuffer yBuffer = ByteBuffer.wrap(yData);
    when(yPlane.getBuffer()).thenReturn(yBuffer);
    when(yPlane.getPixelStride()).thenReturn(1);
    when(yPlane.getRowStride()).thenReturn(width);

    // --- Mock U plane ---
    ByteBuffer uBuffer = ByteBuffer.allocate(width * height / 4);
    PlaneProxy uPlane = mock(PlaneProxy.class);
    when(uPlane.getBuffer()).thenReturn(uBuffer);
    when(uPlane.getPixelStride()).thenReturn(1);
    when(uPlane.getRowStride()).thenReturn(width / 2);

    // --- Mock V plane ---
    ByteBuffer vBuffer = ByteBuffer.allocate(width * height / 4);
    vBuffer.position(vBuffer.limit()); // position == limit
    PlaneProxy vPlane = mock(PlaneProxy.class);
    when(vPlane.getBuffer()).thenReturn(vBuffer);
    when(vPlane.getPixelStride()).thenReturn(1);
    when(vPlane.getRowStride()).thenReturn(width / 2);

    List<PlaneProxy> planes = Arrays.asList(yPlane, uPlane, vPlane);

    ByteBuffer nv21Buffer = ImageProxyUtils.planesToNV21(planes, width, height);
    byte[] nv21 = new byte[nv21Buffer.remaining()];
    nv21Buffer.get(nv21);

    assertEquals(width * height + (width * height / 2), nv21.length);
  }

  /** Three planes over random bytes; with pixel stride 2 V and U share one buffer, as on phones. */
  private static List<PlaneProxy> randomPlanes(
      java.util.Random random, int width, int height, int rowStride, int pixelStride) {
    byte[] y = new byte[rowStride * (height - 1) + width];
    random.nextBytes(y);
    int chromaStride = pixelStride == 2 ? rowStride : rowStride / 2;
    byte[] vu = new byte[chromaStride * (height / 2 - 1) + width];
    random.nextBytes(vu);
    byte[] other = new byte[vu.length];
    random.nextBytes(other);
    ByteBuffer v = ByteBuffer.wrap(vu, 0, vu.length - 1).slice();
    ByteBuffer u =
        pixelStride == 2 ? ByteBuffer.wrap(vu, 1, vu.length - 1).slice() : ByteBuffer.wrap(other);
    return Arrays.asList(
        plane(ByteBuffer.wrap(y), rowStride, 1),
        plane(u, chromaStride, pixelStride),
        plane(v, chromaStride, pixelStride));
  }

  private static PlaneProxy plane(ByteBuffer buffer, int rowStride, int pixelStride) {
    PlaneProxy plane = mock(PlaneProxy.class);
    when(plane.getBuffer()).thenReturn(buffer);
    when(plane.getRowStride()).thenReturn(rowStride);
    when(plane.getPixelStride()).thenReturn(pixelStride);
    return plane;
  }

  @Test
  public void samplePlanes_readsTheSamePixelsAsTheWholeFrame() {
    java.util.Random random = new java.util.Random(7);
    int width = 64;
    int height = 48;
    for (int rowStride : new int[] {width, width + 16}) {
      for (int pixelStride : new int[] {1, 2}) {
        List<PlaneProxy> planes = randomPlanes(random, width, height, rowStride, pixelStride);
        byte[] whole = ImageProxyUtils.planesToNV21(planes, width, height).array();
        // Backwards, with the last row and column and a repeated one.
        int[] columns = new int[] {63, 62, 40, 40, 17, 1, 0};
        int[] rows = new int[] {47, 46, 31, 10, 0};
        byte[] samples = ImageProxyUtils.samplePlanes(planes, width, height, columns, rows);

        assertEquals(3 * columns.length * rows.length, samples.length);
        int luma = 0;
        int chroma = columns.length * rows.length;
        for (int row : rows) {
          for (int column : columns) {
            int vu = width * height + (row / 2) * width + (column / 2) * 2;
            assertEquals(whole[row * width + column], samples[luma++]);
            assertEquals(whole[vu], samples[chroma++]);
            assertEquals(whole[vu + 1], samples[chroma++]);
          }
        }
        for (PlaneProxy plane : planes) {
          assertEquals(0, plane.getBuffer().position());
        }
      }
    }
  }

  @Test
  public void samplePlanes_refusesPixelsOutsideTheFrame() {
    List<PlaneProxy> planes = randomPlanes(new java.util.Random(1), 8, 4, 8, 2);
    assertThrows(
        IllegalArgumentException.class,
        () -> ImageProxyUtils.samplePlanes(planes, 8, 4, new int[] {8}, new int[] {0}));
    assertThrows(
        IllegalArgumentException.class,
        () -> ImageProxyUtils.samplePlanes(planes, 8, 4, new int[] {0}, new int[] {-1}));
  }

  @Test
  public void paddedRowsArePackedExactlyAndSourcePositionsArePreserved() {
    PlaneProxy y = mock(PlaneProxy.class);
    PlaneProxy u = mock(PlaneProxy.class);
    PlaneProxy v = mock(PlaneProxy.class);
    ByteBuffer yBytes = ByteBuffer.wrap(new byte[] {10,11,12,13,0,0,20,21,22,23});
    ByteBuffer uBytes = ByteBuffer.wrap(new byte[] {80,0,81});
    ByteBuffer vBytes = ByteBuffer.wrap(new byte[] {90,0,91});
    yBytes.position(2); uBytes.position(1); vBytes.position(2);
    when(y.getBuffer()).thenReturn(yBytes); when(y.getRowStride()).thenReturn(6);
    when(u.getBuffer()).thenReturn(uBytes); when(u.getRowStride()).thenReturn(4);
    when(v.getBuffer()).thenReturn(vBytes); when(v.getRowStride()).thenReturn(4);
    when(u.getPixelStride()).thenReturn(2); when(v.getPixelStride()).thenReturn(2);
    List<PlaneProxy> planes = Arrays.asList(y,u,v);
    byte[] packed = ImageProxyUtils.planesToNV21(planes,4,2).array();
    assertArrayEquals(new byte[] {10,11,12,13,20,21,22,23,90,80,91,81},packed);
    assertEquals(2,yBytes.position()); assertEquals(1,uBytes.position()); assertEquals(2,vBytes.position());
    assertArrayEquals(packed,ImageProxyUtils.planesToNV21(planes,4,2).array());
  }

  // Creates a mock PlaneProxy with a buffer (of zeroes) of the given size.
  private PlaneProxy mockPlaneProxy(int bufferSize) {
    PlaneProxy plane = mock(PlaneProxy.class);
    ByteBuffer buffer = ByteBuffer.allocate(bufferSize);
    when(plane.getBuffer()).thenReturn(buffer);
    return plane;
  }

  // Creates a mock PlaneProxy with specific data.
  private PlaneProxy mockPlaneProxyWithData(byte[] data) {
    PlaneProxy plane = Mockito.mock(PlaneProxy.class);
    ByteBuffer buffer = ByteBuffer.wrap(Arrays.copyOf(data, data.length));
    when(plane.getBuffer()).thenReturn(buffer);

    // Set pixelStride and rowStride to safe defaults for tests
    // For Y plane: pixelStride = 1, rowStride = width (approximate)
    when(plane.getPixelStride()).thenReturn(1);
    when(plane.getRowStride()).thenReturn(data.length); // rowStride ≥ width

    return plane;
  }
}
