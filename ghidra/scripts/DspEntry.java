// Pre-script for the DSP 0 program (Xtensa, see docs/pipeline.md): start at the reset code and at every "entry a1,n".
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;

public class DspEntry extends GhidraScript {
    public void run() throws Exception {
        Address base = currentProgram.getMinAddress();
        byte[] b = new byte[(int) currentProgram.getMemory().getSize()];
        currentProgram.getMemory().getBytes(base, b);
        for (int i = 0xC00; i < b.length - 3; i += 4) {
            if ((b[i] & 0xFF) == 0x36 && (b[i + 1] & 0xF) == 1) {
                disassemble(base.add(i));
                createFunction(base.add(i), null);
            }
        }
        disassemble(toAddr(0xC1000DE0L));
        createFunction(toAddr(0xC1000DE0L), "start");
    }
}
