with Interfaces; use Interfaces;

package body Fhcss_Lfsr with SPARK_Mode is
   function Step (S : Word16) return Word16 is
   begin
      if (S and 1) /= 0 then
         return Shift_Right (S, 1) xor 16#B400#;
      else
         return Shift_Right (S, 1);
      end if;
   end Step;

   function Reset (Seed : Word16) return Hopper is
   begin
      return (State => Seed, Prev => 0);
   end Reset;

   procedure Next (H : in out Hopper; C : out Channel_Index) is
      Ch : Natural;
   begin
      H.State := Step (H.State);
      Ch := Natural (H.State mod Channel_Count);
      if Ch = H.Prev then
         Ch := (Ch + 1) mod Channel_Count;
      end if;
      C := Ch;
      H.Prev := C;
   end Next;
end Fhcss_Lfsr;
