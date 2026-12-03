package pl.maciej.jarvispanel;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** PCM 16-bit mono → plik WAV zakodowany w base64 (do wysłania próbek głosu na malinkę). */
final class Base64Wav {
    private Base64Wav() {
    }

    static String wav(short[] pcm, int rate) {
        int dane = pcm.length * 2;
        ByteBuffer b = ByteBuffer.allocate(44 + dane).order(ByteOrder.LITTLE_ENDIAN);
        b.put(new byte[]{'R', 'I', 'F', 'F'}).putInt(36 + dane).put(new byte[]{'W', 'A', 'V', 'E'});
        b.put(new byte[]{'f', 'm', 't', ' '}).putInt(16).putShort((short) 1).putShort((short) 1)
                .putInt(rate).putInt(rate * 2).putShort((short) 2).putShort((short) 16);
        b.put(new byte[]{'d', 'a', 't', 'a'}).putInt(dane);
        for (short s : pcm) b.putShort(s);
        return android.util.Base64.encodeToString(b.array(), android.util.Base64.NO_WRAP);
    }
}
