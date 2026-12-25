import type { ComponentProps } from 'react'
import * as Primitive from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import { cn } from '@/lib/utils'

export const Dialog = Primitive.Root
export const DialogTitle = Primitive.Title
export const DialogDescription = Primitive.Description
export const DialogClose = Primitive.Close

export function DialogContent({className, children, ...props}: ComponentProps<typeof Primitive.Content>) {
  return <Primitive.Portal>
    <Primitive.Overlay className="dialog-shade fixed inset-0 z-40 bg-[#142f27]/42" />
    <Primitive.Content className={cn('dialog-panel fixed left-1/2 top-1/2 z-50 max-h-[92dvh] w-[min(92vw,490px)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-3xl bg-white p-6 shadow-2xl sm:p-8', className)} {...props}>
      {children}
      <Primitive.Close disabled={props['aria-busy'] === true} className="absolute top-5 right-5 rounded-lg p-2 text-muted-foreground hover:bg-muted" aria-label="关闭">
        <X size={18}/>
      </Primitive.Close>
    </Primitive.Content>
  </Primitive.Portal>
}
