// Disassembly listing with bytes. Run through ghidra/gq.
// args: OUT START END [force]     any 4th argument forces Thumb disassembly of the range first
// @category Nikon
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.*;
import java.io.*;
public class Asm extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs(); PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    long s=Long.decode(a[1]), e=Long.decode(a[2]); if (a.length>3) new ghidra.app.cmd.disassemble.ArmDisassembleCommand(toAddr(s), new ghidra.program.model.address.AddressSet(toAddr(s),toAddr(e)), true).applyTo(currentProgram, monitor);
    InstructionIterator it = currentProgram.getListing().getInstructions(new ghidra.program.model.address.AddressSet(toAddr(s),toAddr(e)), true);
    while (it.hasNext()) { Instruction i = it.next(); StringBuilder b=new StringBuilder();
      for (byte x : i.getBytes()) b.append(String.format("%02x",x));
      out.println(i.getAddress()+"  "+String.format("%-10s",b)+"  "+i); }
    out.close();
  }
}
