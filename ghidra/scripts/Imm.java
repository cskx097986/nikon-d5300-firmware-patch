// Functions whose instructions use ALL the given constants. Run through ghidra/gq.
// args: OUT IMM [IMM ...]
// @category Nikon
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.*;
import ghidra.program.model.scalar.Scalar;
import java.io.*; import java.util.*;
public class Imm extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs(); PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    Set<Long> want = new HashSet<>(); for (int i=1;i<a.length;i++) want.add(Long.decode(a[i]));
    Listing L = currentProgram.getListing();
    for (Function f : L.getFunctions(true)) {
      Set<Long> got = new HashSet<>();
      for (Instruction ins : L.getInstructions(f.getBody(), true))
        for (int o=0;o<ins.getNumOperands();o++) for (Object x : ins.getOpObjects(o))
          if (x instanceof Scalar) { long v=((Scalar)x).getUnsignedValue(); if (want.contains(v)) got.add(v); }
      if (got.size()==want.size()) out.println(f.getEntryPoint()+" "+f.getName()+" size="+f.getBody().getNumAddresses());
    }
    out.close();
  }
}
