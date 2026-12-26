import BestOCRMCPCore

// Thin entry — everything testable lives in BestOCRMCPCore.
let server = BestOCRMCPServer()
await server.run()
