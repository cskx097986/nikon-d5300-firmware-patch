// Ghidra pre-script for D5300 block 0 (big-endian MIPS, base 0xBFC00000).
// A raw import has no entry points, so auto-analysis finds nothing unless it is told where the reset code starts.
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;

public class Block0Entry extends GhidraScript {
    @Override
    public void run() throws Exception {
        disassemble(toAddr("0xbfc00000"));
        Address reset = toAddr("0xbfc00500");
        disassemble(reset);
        createFunction(reset, "reset");
        println("BLOCK0 reset code at " + reset);
    }
}
